# Deep review

For changes where correctness depends on invariants, lifetimes,
concurrency, boundaries between languages or platforms, or error
handling.

## Scope

The diff, and everything its correctness depends on: the invariants it
relies on, the code paths it changes, failure and cleanup paths.

## Focus

1. **Invariants.** Which ones does the change rely on, and do they hold
   on every path, including errors?
2. **Lifetimes and resources.** Ownership, cleanup, leaks.
3. **Boundaries.** Conversions and errors between languages, processes
   and platforms.
4. **Tests.** Do they exercise the failure paths, not only success?

You may build the code and run its tests in the workspace, with the
project's documented commands.
