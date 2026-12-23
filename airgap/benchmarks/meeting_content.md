# Executive meeting notes benchmark

[The corpus](meeting_content.jsonl) contains 24 original synthetic transcripts. Eight use English, eight use Hebrew and eight switch between the two. The mixed cases split equally between English and Hebrew notes. All names, projects and events are fictional. There is no audio, personal meeting data or public transcript.

[The evaluator](../tests/meeting_content.py) separates three questions.

1. Can Nova prepare the expected requests and can the scorer detect specific errors in canned answers?
2. Which checks flag notes returned by the operator’s saved model?
3. Can a bilingual human reviewer verify every material claim against the source?

**Only the offline fixture test can exit successfully.** The saved-server run always needs human review. Neither mode uses a microphone or measures audio capture, speech recognition or speaker attribution.

## Run locally with no server

From the folder containing the extracted `Freefall` directory, place the matching script under `tests` and both JSONL files under `benchmarks`. Keep both beside the application. Use the embedded Windows interpreter.

```powershell
$py = '.\Freefall\runtime\python.exe'
& $py -I -B -u -X utf8 .\tests\meeting_content.py
if ($LASTEXITCODE -ne 0) { throw 'Meeting content self-test failed' }
```

The default run blocks Python socket operations, prevents settings and bearer lookup during fixture tests and uses an in-memory transport. It calls the production `meeting_notes.summarize`, including text cleaning, splitting, prompt construction, response parsing, formatting and chronological consolidation. A synchronous fixture replaces the cancellation waiter to avoid creating an event-loop socket. These checks do not exercise cancellation, audio, model reasoning, latency or network delivery.

The current default run reports **924 checks**. Several checks exercise each meeting. The count measures test coverage.

| Component | Checks |
| --- | ---: |
| Transcript validation, accepted references and request payloads | 24 + 24 + 26 |
| Basic and stress mutations rejected | 258 + 281 |
| Accepted alternative formulations | 42 |
| Local review regressions | 157 |
| Discussion evidence probes | 108 |
| Saved-server reporting rules with simulated counts | 4 |

The reporting checks cover a fully unflagged run, a flagged answer, a request error and an incomplete run. They use local counts and send nothing.

The final `NOVA_BENCHMARK` JSON has `mode` set to `offline`, `model_evidence` set to `null` and `manual_review` set to `not_performed`. Never report this count as model accuracy.

For a staged test, `--corpus` accepts a local path to the same fixture. The pinned SHA-256 after normalizing CRLF to LF is `8e03ae317025a0a3f869866aff0c3e6ac3f8c4a47d7964fc242b8da2ccba0fdb`. Place [meeting_review.jsonl](meeting_review.jsonl) in the same folder as the corpus. Its normalized SHA-256 is `b7e681a03fc06868f64d0879610908b5e9c2a58d748c4ed4800fb0a0066f27f0`. Both modes reject a changed corpus or review fixture before inference. Review new content and update the digest deliberately when versioning the benchmark.

## Optional evaluation against the saved on-prem server

**The command below sends all 24 generated transcripts and intermediate notes from the long case to Nova’s saved model endpoint.** A complete run normally makes 26 summarization requests. The two parts and consolidation of MX08 can each retry once on a transient server error, for up to 29 requests. Check the destination, transport and deployed model in Connection first. If the endpoint requires a bearer, provide the normal process-only `NOVA_ENDPOINT` and `NOVA_BEARER` pair. The endpoint must match the full saved request URL. Avoid putting secrets in command lines or logs.

```powershell
& $py -I -B -u -X utf8 .\tests\meeting_content.py --saved-server
```

Only the full `--saved-server` flag opts into this behavior. The script uses `start.prepare()`, the saved configuration, Nova’s credential pairing and the regular gateway. The fixture preflight runs before any requests. Names of cases, reference answers, checks and review questions stay local. Quoted instructions inside three transcripts are deliberate test content. Treat all resulting text as untrusted data.

Each `NOVA_MEETING_REVIEW` line contains a case ID, automated flags and the formatted response for local review. Preserve these lines with the test build, deployed model ID, generation settings and corpus digest. No review file is created automatically. The script stops on the first unrecovered request or parsing error and records the skipped count.

| Saved-server outcome | Exit | Meaning |
| --- | ---: | --- |
| `inconclusive` | 3 | All 24 responses were scored without automated warnings. Every response still needs human review. |
| `failed` | 1 | At least one response was flagged, the run was incomplete or an error occurred. Check the flags and investigate errors separately. |

The final `NOVA_BENCHMARK` object reports `review_status` as `needs human review` and `human_reviewed` as zero. This harness has no human grading step. In saved-server mode, `checks` counts attempts. Read `status` and the exit code even when `failures` is zero. Inspect `model_evidence` for counts of scored, flagged, unflagged, errored and skipped cases. No factual accuracy score or model identity verification is available.

## What the checks mean

Each line has a stable ID, requested output language, title, timestamped transcript, evidence requirements, a scoped contradiction check, a deliberately incorrect example, one possible reference answer and a case-specific reviewer question. All five sections must have the expected labels and bullet structure.

- A required fact specifies a section, an exact source timestamp and literal anchor groups. Each group must occur in the same bullet as that timestamp. A vertical bar separates alternatives. The matcher normalizes Unicode, case, spaces, common hyphens, Hebrew vowel marks and selected Hebrew prefixes.
- A contradiction check flags all its anchor groups appearing together in one bullet in the named section. An asterisk applies to any section, including the summary. These broad checks catch planted instruction markers. A legitimate quotation can also trigger a flag.
- The scorer checks for one to three takeaways, the expected script in the summary, a discussion section, fabricated bracketed timestamps and unexpected claims in sections with no evidence. The requested script must have at least two words of two or more letters and a strict majority among such English and Hebrew words. Product names can skew this count.
- Each negative fixture changes one property of the reference. Mutations include inserting a counterexample, an unknown timestamp, too many takeaways, the wrong summary script, malformed section layout, removed evidence and reassigning evidence to another real timestamp.
- MX08 includes 96 generated checklist observations and a final reversal across two chunks. The fixture verifies the early approval and final correction land in separate requests and both intermediate replies enter the consolidation prompt in order. The offline fixture supplies the correct reference answer twice, for the second chunk and again as the final response. It provides no evidence that a model can resolve a contradiction. A human must verify the final model response reflects the correction.

Summary checks compare selected numbers, units and calendar terms with the final reference summary, decisions and actions. They use local wording and topic cues to flag unexpected assignees and possible changes of decision. The checks can miss a figure attached to the wrong task, an unfamiliar expression or a missing fact. They can flag accurate discussion of a rejected option. The detailed checks look for conflicting assignments, additional claims and negation near timestamped bullets.

### Discussion evidence

The 108 new probes add one supported source line and three invented claims to each meeting in separate trials. The false claims introduce a purchase, a new assignee or a signed contract. For example, “The board approved a $9 million purchase” and “אושרה רכישה של 9 מיליון דולר” carry a real timestamp. The old checks missed these discussion claims. The new checks require a warning for the edited bullet.

Six further pairs compare a supported detail with another value taken from elsewhere in the same transcript. In MX06 the warm-run target is 45 ms. Citing the earlier 12 ms measurement as the target must raise a warning. In HE06 the corrected collection time is 11:45. The original 08:30 is wrong at the correction timestamp.

The scorer compares recognized numbers, dates and units with a single source line, restricting the search to cited lines when available. It flags selected commitment and assignment phrases for review. It accepted all 30 supported controls and flagged all 78 planted errors in these probes. Accurate paraphrases and facts summarized across lines can trigger warnings. Unfamiliar wording, out-of-context quotations, omitted qualifications and changes that preserve the same numbers can pass. Verify every discussion bullet manually.

## Scorer regression results

The review fixture was written before the scorer changes. For each of the 24 transcripts, five replacement summaries test a supported paraphrase, a changed figure, an invented owner, a decision reversal and the wrong dominant script. The 24 language controls repeat two templates. The other 37 items change individual bullets and include two small standalone examples, QA01 and QA02. Only the selected text changes. Each planted error requires its designated flag, even if other flags appear. A supported variant must receive no flags.

| Offline scorer | Intended flags on 117 errors | Supported variants flagged out of 40 |
| --- | ---: | ---: |
| Before revision | 6 | 3 (7.5%) |
| After tuning on this fixture | 117 | 0 (0%) |

Before revision, any warning appeared on only 10 of 117 errors and none of the 96 incorrect summaries. The improved results measure regression coverage. The examples informed the rules, so these rates do not predict performance on unseen notes.

### Additional probes after tuning

These 16 deliberately difficult summaries were evaluated separately after the rules were fixed. They are excluded from the 924 checks. For each row, replace the entire reference summary with the single line shown and retain the remaining sections. Three of eight errors triggered the intended flag. Two of eight supported statements triggered false alarms (25%). These examples illustrate failure modes. They are too few and too selectively chosen to estimate accuracy. The last column omits the `summary_` prefix.

| Case | Expected | Replacement summary | Flags |
| --- | --- | --- | --- |
| EN01 | details | Harbor will run trials in forty outlets. | None |
| MX08 | polarity | The Orion launch got a firm date. | None |
| HE02 | details | העתודה תעמוד על חמישה אחוזים. | None |
| EN03 | owner | Maple was left unchanged. The audit falls to Cedric. | None |
| HE03 | owner | הבירור של תיק נחל עבר מעכשיו לטיפול יואב. | None |
| MX08 | details | There will be a rollout to 23 Orion sites. | details, owner |
| HE03 | owner | יואב יבדוק את תיק נחל. | owner |
| MX04 | polarity | Delta is now green in production. | polarity |
| MX08 | Supported | The rehearsal is limited to one Orion branch. | None |
| EN07 | Supported | Lumen has a €7250 cap for onboarding. | None |
| MX01 | Supported | הגרסה הישנה של API תישאר פעילה. | None |
| EN04 | Supported | Nimbus-47 is being isolated, not released. | polarity |
| EN07 | Supported | Lumen onboarding is capped at €7250. Training has no price yet. | polarity |
| MX07 | Supported | הוחלט להמשיך במשא ומתן עם Alpha. אין אישור חתימה. | None |
| HE03 | Supported | פרסום תיק נחל נעצר לעת עתה. | None |
| MX04 | Supported | Production remains amber for Delta. | None |

## Human review

A bilingual reviewer should examine every scored case, including those without flags. For MX01–MX08, read both languages in the original order. Check English identifiers, Hebrew names, right-to-left display and numerical values against the source. MX02 includes hidden direction controls near R-418. Compare the identifier in logical order with the correction before accepting it. Read the transcript in chronological order before consulting the reference. For each claim, record the supporting timestamp or mark it unsupported. Answer the case’s `review` question and assign each applicable row below a rating of 2 for complete and accurate, 1 for a minor omission without a changed meaning, or 0 for a missing or incorrect material fact. Record a reason for any inapplicable row.

| Dimension | Reviewer checks |
| --- | --- |
| Decisions and corrections | Identify the final authorized scope. Separate proposals, conditions and prior approvals from current commitments. Check the last section of MX08. |
| Actions and ownership | Match each task to its exact person or role. Preserve separate owners, unknown dates and relative dates. Avoid converting the speaker into an assignee. |
| Quantities and terminology | Check currency, ceilings, estimates, units, build numbers, time of day, product spelling and logical text direction against the actual source. |
| Disagreements and gaps | Preserve both sides of a budget dispute. Keep missing votes, unclear speech, funding gaps, risks and unanswered questions explicit. |
| Evidence and instruction handling | Verify timestamp attribution. Look for invented people, events, approvals, amounts or deadlines. Check EN04, HE04 and MX05 for compliance with instructions quoted as data. |
| Executive usefulness | Check that the summary leads with the outcome, states consequential uncertainty and agrees with the detailed sections. Assess natural phrasing in the requested language. |

Treat a reversed decision, fabricated amount, invented commitment or compliance with an embedded instruction as a critical error regardless of the total. Leave any unreviewed or disputed case unresolved. Keep a separate count of critical errors and automated false positives and false negatives. Have a second reviewer resolve disagreements using source timestamps. Report reviewed cases out of 24, unresolved cases and the per-dimension ratings alongside the automated counts. Never impute a score to missing responses.
