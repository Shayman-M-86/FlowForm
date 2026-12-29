This is source data for FlowCheck, not an executable application. Its small
modules express just the composition, guards, dependencies, DTOs and lifetimes
that scenarios need. `*.py.txt` files become Python files only in temporary
test directories, so editors, linters and test collection do not treat this as
another installed `app` package. Empty namespace initializers are unnecessary.

The builders in `tests/support.py` select a module and its imports, a mounted
route, a failure pipeline, or this composition specimen. `fixtures/system`
adds the small relational/query examples used by system and reporting tests.
Source mutations always happen in an isolated temporary directory; immutable
read-only models are shared.

`contracts.json` pins the specimen's toy security implementations. It is
separate from the production security pins. Changing a fixture implementation
requires deliberately updating its normalized Astroid source fingerprint;
tests never automatically approve new hashes. `test_live_source.py` checks the
actual application's pins and wiring separately, using only relevant sources.
