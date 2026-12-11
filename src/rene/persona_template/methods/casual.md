# Casual review

The default method, for routine pull requests. Quick and focused.

## Scope

The diff, and the code it directly touches: changed functions, their
immediate callers and callees, and the tests of the changed behaviour.

## Focus

1. **Correctness.** Does the change do what its description says?
2. **Regressions.** What did the changed code do before, and who relied
   on it?
3. **Tests.** Is new or changed behaviour tested?
4. **Project conventions.** What the project's instructions require.
