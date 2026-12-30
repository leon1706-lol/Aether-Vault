"""Compile an extension's source files at once, used by both `setup.py`. pybind11's helper does not reach MSVC's compiler class."""
import os
from concurrent.futures import ThreadPoolExecutor


def compile_in_parallel(compiler, workers: int = 0) -> None:
    original = compiler.compile

    def compile(sources, *args, **kwargs):
        if not getattr(compiler, "initialized", True):
            compiler.initialize()  # MSVC finds its tools on first use, which is not safe from several threads
        with ThreadPoolExecutor(workers or os.cpu_count() or 1) as pool:
            return [made for objects in pool.map(lambda source: original([source], *args, **kwargs), sources) for made in objects]

    compiler.compile = compile
