# Python compatibility repairs

The media overlay uses a valid local default BASE_IMAGE and keeps the existing
hash-locked Python wheels and distribution versions. After installing them it
checks the installed wheel RECORD hashes, repairs only the reviewed predicate
comparisons in iterdir's four walkers and the finally-return in p115client's
get_remaining_open_count, updates the affected RECORD rows, and records the
original/final digests. The iterdir change distinguishes bool from int exactly
as its documented traversal policy requires. p115client still returns partial
counts on ordinary exceptions and closes opened resources, but cancellation
and other BaseException subclasses are no longer overridden by a return in
finally.

The two affected modules must compile with SyntaxWarning treated as an error,
both at build time and in the offline non-root candidate smoke test. An unknown
source layout or a digest mismatch stops promotion rather than applying an
unreviewed patch. No global warnings filter is installed. Already-clean
versions are not rewritten. The repair is overlay-only and does not require
a new MP base image. Old candidates must be rebuilt.

Host regression: python3 docker/hardened/tests/test_patch_python_warnings.py.
Full wheel/CPython 3.14 verification is performed during the image build.
