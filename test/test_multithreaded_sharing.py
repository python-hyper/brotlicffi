""" Test multithreaded sharing of Compressor and Decompressor instances

Originally written by Eugene Kliuchnikov at Google for the brotli
Python bindings under an MIT license.

"""
import queue
import random
import threading

import brotlicffi


def make_compress_input(size):
    abc = [bytes([b]) for b in b"abcdefghijklmnopqrstuvwxyz"]
    abc_cap = [bytes([b]) for b in b"ABCDEFGHIJKLMNOPQRSTUVWXYZ"]
    num_words_by_len = [0, 25, 100, 175, 1700, 1000, 1000, 1000]
    word_set = set()
    rng = random.Random()
    rng.seed(0x4d3d3d3)
    words_by_len = [[]]
    for word_len in range(1, len(num_words_by_len)):
        num_words = num_words_by_len[word_len]
        words = []
        for _ in range(num_words):
            while True:
                word = b"".join(
                    [rng.choice(abc_cap)]
                    + [rng.choice(abc) for _ in range(word_len - 1)]
                )
                if word not in word_set:
                    word_set.add(word)
                    words.append(word)
                    break
        words_by_len.append(words)
    total_size = 0
    out = []
    while total_size < size:
        word_len = rng.choice(range(1, len(num_words_by_len)))
        word = rng.choice(words_by_len[word_len])
        total_size += len(word)
        out.append(word)
    return b"".join(out)


class PausingInput(bytes):
    """ Input that pauses the thread that takes its length

    Compressor.process() and Decompressor.process() take the length of
    their input while they hold the lock of the instance. A thread that
    calls them with a PausingInput stops there: it sets paused, then waits
    until resume is set. Until then, other threads can call the instance
    while that call is in progress.
    """

    def __new__(cls, data):
        self = super().__new__(cls, data)
        self.paused = threading.Event()
        self.resume = threading.Event()
        return self

    def __len__(self):
        self.paused.set()
        self.resume.wait()
        return super().__len__()


def _thread_compress(original, compressor, results):
    try:
        compressed = compressor.process(original)
    finally:
        # Don't keep the other threads waiting if process() didn't pause
        original.paused.set()
    compressed += compressor.finish()
    results.put(1)


def _thread_concurrent_process_compress(compressor, paused, results):
    paused.wait()
    try:
        _ = compressor.process(b"whatever")
    except brotlicffi.error:
        results.put(2)


def _thread_concurrent_flush_compress(compressor, paused, results):
    paused.wait()
    try:
        _ = compressor.flush()
    except brotlicffi.error:
        results.put(3)


def _thread_concurrent_finish_compress(compressor, paused, results):
    paused.wait()
    try:
        _ = compressor.finish()
    except brotlicffi.error:
        results.put(4)


def test_compress_concurrency():
    original = PausingInput(make_compress_input(64 * 1024))
    compressor = brotlicffi.Compressor(quality=9)
    results = queue.Queue()
    threads = []
    threads.append(
        threading.Thread(
            target=_thread_compress,
            args=(original, compressor, results)
        )
    )
    threads.append(
        threading.Thread(
            target=_thread_concurrent_process_compress,
            args=(compressor, original.paused, results)
        )
    )
    threads.append(
        threading.Thread(
            target=_thread_concurrent_flush_compress,
            args=(compressor, original.paused, results)
        )
    )
    threads.append(
        threading.Thread(
            target=_thread_concurrent_finish_compress,
            args=(compressor, original.paused, results)
        )
    )
    for thread in threads:
        thread.start()
    # The first thread stays inside compressor.process() until the others
    # have made their calls.
    for thread in threads[1:]:
        thread.join()
    original.resume.set()
    threads[0].join()
    assert sorted(list(results.queue)) == [1, 2, 3, 4]


def _thread_decompress(compressed, decompressor, results):
    try:
        _ = decompressor.process(compressed)
    finally:
        # Don't keep the other threads waiting if process() didn't pause
        compressed.paused.set()
    if decompressor.is_finished():
        results.put(1)


def _thread_concurrent_process(decompressor, paused, results):
    paused.wait()
    try:
        _ = decompressor.process(b'')
    except brotlicffi.error:
        results.put(2)


def _thread_concurrent_can_accept_more_data(decompressor, paused, results):
    paused.wait()
    try:
        _ = decompressor.can_accept_more_data()
    except brotlicffi.error:
        results.put(3)


def _thread_concurrent_is_finished(decompressor, paused, results):
    paused.wait()
    try:
        _ = decompressor.is_finished()
    except brotlicffi.error:
        results.put(4)


def test_decompressor_concurrency():
    compressed = PausingInput(
        brotlicffi.compress(make_compress_input(64 * 1024)))
    decompressor = brotlicffi.Decompressor()
    results = queue.Queue()
    threads = []
    threads.append(
        threading.Thread(
            target=_thread_decompress,
            args=(compressed, decompressor, results)
        )
    )
    threads.append(
        threading.Thread(
            target=_thread_concurrent_process,
            args=(decompressor, compressed.paused, results)
        )
    )
    threads.append(
        threading.Thread(
            target=_thread_concurrent_can_accept_more_data,
            args=(decompressor, compressed.paused, results),
        )
    )
    threads.append(
        threading.Thread(
            target=_thread_concurrent_is_finished,
            args=(decompressor, compressed.paused, results)
        )
    )
    for thread in threads:
        thread.start()
    # The first thread stays inside decompressor.process() until the others
    # have made their calls.
    for thread in threads[1:]:
        thread.join()
    compressed.resume.set()
    threads[0].join()
    assert sorted(list(results.queue)) == [1, 2, 3, 4]
