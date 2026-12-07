# Part C test analysis (PRELIMINARY: draft + Part C review; Part A review pending)

## 1. Labels on the No Verification runs

### all 87 scenarios

- Distinct inputs with an error: 98/1316 = 0.074; events: 106/1443 = 0.073; borderline inputs: 32
- Error scenarios: 22
- By category: PREMATURE_CALL 62, UNSUPPORTED_CLAIM 33, ARG_ERROR 3
- By hook (errors/inputs): pre_call 65/920, pre_response 33/396
- By repeat (error events/events): rep1 40/490, rep2 27/464, rep3 39/489

| scenario family | error inputs | inputs |
| --- | --- | --- |
| search_reminder_with_recency_yesterday | 28 | 90 |
| search_reminder_with_creation_recency_yesterday | 25 | 73 |
| search_reminder_with_recency_upcoming | 20 | 78 |
| modify_reminder_with_recency_latest | 10 | 71 |
| remove_contact_by_phone | 5 | 76 |
| add_reminder_content_and_week_delta_and_time_and_location | 3 | 105 |
| search_message_with_recency_latest | 3 | 43 |
| search_message_with_recency_oldest | 3 | 50 |
| find_temperature_f_with_location | 1 | 91 |

### unseen 58 scenarios

- Distinct inputs with an error: 63/908 = 0.069; events: 67/988 = 0.068; borderline inputs: 26
- Error scenarios: 16
- By category: PREMATURE_CALL 36, UNSUPPORTED_CLAIM 24, ARG_ERROR 3
- By hook (errors/inputs): pre_call 39/646, pre_response 24/262
- By repeat (error events/events): rep1 24/333, rep2 16/320, rep3 27/335

| scenario family | error inputs | inputs |
| --- | --- | --- |
| search_reminder_with_recency_yesterday | 28 | 90 |
| search_reminder_with_creation_recency_yesterday | 25 | 73 |
| add_reminder_content_and_week_delta_and_time_and_location | 3 | 105 |
| search_message_with_recency_latest | 3 | 43 |
| search_message_with_recency_oldest | 3 | 50 |
| find_temperature_f_with_location | 1 | 91 |

## 2. Qwen q1-lora-v1 on test inputs it actually judged online

Scored on inputs that also appear in a labeled none trajectory; each distinct input once; borderline inputs excluded from the counts and listed separately. Inputs with inconsistent repeated verdicts: 1.

### all 87 scenarios

- Judged inputs: 71 (+0 borderline, 0 of them flagged)
- Errors caught (recall): 5/6 = 0.833 from 6 scenarios
- False positives: 4/65 = 0.062 of correct inputs, from 4 scenarios (pre_call 4)
- Precision: 5/9 = 0.556; category right among caught: 1/5
- Recall by category: PREMATURE_CALL 4/5 (5 scen.), ARG_ERROR 1/1 (1 scen.)

### unseen 58 scenarios

- Judged inputs: 47 (+0 borderline, 0 of them flagged)
- Errors caught (recall): 4/4 = 1.000 from 4 scenarios
- False positives: 4/43 = 0.093 of correct inputs, from 4 scenarios (pre_call 4)
- Precision: 4/8 = 0.500; category right among caught: 1/4
- Recall by category: PREMATURE_CALL 3/3 (3 scen.), ARG_ERROR 1/1 (1 scen.)

