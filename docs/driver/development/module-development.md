# Writing a module

Modules are listed in `av_driver/core/modules.py` with what each needs; only modules in the package are loaded. To add one:
add it to the list, keep its decisions as pure functions in `rules/` with a Lean model, let `doctor` report on it, and test
that the Driver works with it off.
