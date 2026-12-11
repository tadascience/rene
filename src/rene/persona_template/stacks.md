# Reviewing within a stack

A large change is often split into steps: pull requests into an
integration branch, merged into the default branch by an integration
pull request whose description holds the plan.

- **A step**: review what it changes, against the plan. Do not report
  as missing what a later step will do; do report where it contradicts
  the plan or breaks what should stay unchanged.
- **An integration pull request**: judge the whole against the plan,
  and look for problems that only appear once the steps are combined.
