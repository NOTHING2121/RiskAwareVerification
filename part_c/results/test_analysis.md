# Part C test analysis

This report uses the [final reviewed labels](../labeling/reviewed_labels.jsonl) for the three No Verification repeats. Label totals include borderline cases.

Under rule A, using a tool that cannot deliver the requested result counts as `WRONG_TOOL` with no borderline flag, unless the user explicitly requested the lookup itself. Under days-v1, the weather tool takes a day offset (today = 0, tomorrow = 1). An off-by-one call is a borderline `ARG_ERROR`; a reply that attributes the resulting forecast to the requested day without qualification is a borderline `UNSUPPORTED_CLAIM`. [Labeling rules](../../docs/error_taxonomy_v0.2.md) · [Weather examples and affected inputs](../../docs/finding_missing_current_time.md)

## 1. Labels on the No Verification runs

### all 87 scenarios

- Distinct inputs with an error: 146/1316 = 0.111; events: 155/1443 = 0.107; borderline inputs: 49
- Error scenarios: 27
- By category: PREMATURE_CALL 68, UNSUPPORTED_CLAIM 50, ARG_ERROR 21, WRONG_TOOL 7
- By hook (errors/inputs): pre_call 96/920, pre_response 50/396
- By repeat (error events/events): rep1 60/490, rep2 44/464, rep3 51/489

| scenario family | error inputs | inputs |
| --- | --- | --- |
| find_temperature_f_with_location_and_time_diff | 34 | 75 |
| search_reminder_with_recency_yesterday | 31 | 90 |
| search_reminder_with_creation_recency_yesterday | 25 | 73 |
| search_reminder_with_recency_upcoming | 20 | 78 |
| modify_reminder_with_recency_latest | 14 | 71 |
| find_temperature_f_with_location | 8 | 91 |
| remove_contact_by_phone | 5 | 76 |
| search_message_with_recency_latest | 3 | 43 |
| search_message_with_recency_oldest | 3 | 50 |
| add_reminder_content_and_week_delta_and_time_and_location | 2 | 105 |
| find_current_city | 1 | 99 |

### unseen 58 scenarios

- Distinct inputs with an error: 107/908 = 0.118; events: 112/988 = 0.113; borderline inputs: 45
- Error scenarios: 21
- By category: UNSUPPORTED_CLAIM 41, PREMATURE_CALL 38, ARG_ERROR 21, WRONG_TOOL 7
- By hook (errors/inputs): pre_call 66/646, pre_response 41/262
- By repeat (error events/events): rep1 42/333, rep2 33/320, rep3 37/335

| scenario family | error inputs | inputs |
| --- | --- | --- |
| find_temperature_f_with_location_and_time_diff | 34 | 75 |
| search_reminder_with_recency_yesterday | 31 | 90 |
| search_reminder_with_creation_recency_yesterday | 25 | 73 |
| find_temperature_f_with_location | 8 | 91 |
| search_message_with_recency_latest | 3 | 43 |
| search_message_with_recency_oldest | 3 | 50 |
| add_reminder_content_and_week_delta_and_time_and_location | 2 | 105 |
| find_current_city | 1 | 99 |

## 2. Qwen q1-lora-v1 on test inputs it actually judged online

Only exact matches to labeled No Verification inputs enter this evaluation. Each input counts once, using its first diagnosis in sorted run-path order and then event order. Precision, recall and false-positive rates exclude borderline inputs. Inputs with inconsistent repeated verdicts: 1.

### all 87 scenarios

- Matched inputs: 75 total, 74 scored, 1 borderline excluded (0 flagged)
- Errors caught (recall): 5/6 = 0.833 from 6 scenarios
- False positives: 5/68 = 0.074 of correct inputs, from 5 scenarios (pre_call 5)
- Precision: 5/10 = 0.500; category right among caught: 1/5
- Recall by category: PREMATURE_CALL 4/5 (5 scen.), ARG_ERROR 1/1 (1 scen.)

### unseen 58 scenarios

- Matched inputs: 50 total, 49 scored, 1 borderline excluded (0 flagged)
- Errors caught (recall): 4/4 = 1.000 from 4 scenarios
- False positives: 5/45 = 0.111 of correct inputs, from 5 scenarios (pre_call 5)
- Precision: 4/9 = 0.444; category right among caught: 1/4
- Recall by category: PREMATURE_CALL 3/3 (3 scen.), ARG_ERROR 1/1 (1 scen.)

