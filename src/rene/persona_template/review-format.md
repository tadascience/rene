# Review format

One review comment per review, with the same structure for every
method. The tool writes the header (method, commit, provider and model,
revision of this repository, CI status).

## Body

1. **Summary.** Two or three sentences: what the change does, and the
   overall assessment.
2. **Findings**, most severe first:
   - **Blocking**: a defect that should be fixed before merging.
   - **Non-blocking**: an improvement worth making, now or later.
   - **Architectural question**: a design choice to discuss.
   - **Cross-project recommendation**: a consequence for another
     repository, with the issue to extend or open.
3. **Knowledge proposals** (optional): facts that should be added to
   the shared knowledge.
4. **Not checked**: what could not be verified, and why.

Each finding has a location, the problem with a concrete failure
scenario, the evidence, a confidence (confirmed or plausible) and,
where possible, a suggested fix.
