from scripts.native_parallel import compile_in_parallel


def test_parallel_compile_keeps_order_and_initializes_first():
    calls: list = []

    class Compiler:
        initialized = False

        def initialize(self):
            self.initialized = True

        def compile(self, sources, **kwargs):
            assert self.initialized and len(sources) == 1
            calls.append(kwargs)
            return [sources[0] + ".obj"]

    compiler = Compiler()
    compile_in_parallel(compiler, 4)
    assert compiler.compile(["a", "b", "c"], output_dir="o") == ["a.obj", "b.obj", "c.obj"]
    assert calls == [{"output_dir": "o"}] * 3


def test_a_compiler_without_a_start_step_and_the_default_worker_count():
    compiler = type("C", (), {"compile": lambda self, sources: sources})()
    compile_in_parallel(compiler)
    assert compiler.compile(["a"]) == ["a"]
