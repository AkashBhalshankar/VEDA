# Extra study plans

Drop another plan file here (any name, `.json`) in the same format as `study_plan.json`:

```json
{
 "plan": "GATE preparation",
 "start_date": "2027-03-01", "end_date": "2027-05-30", "hours_per_day": 4,
 "days": [
  {"day": 1, "date": "2027-03-01", "weekday": "Monday", "week": 1, "off": false, "focus": "Engineering maths",
   "tasks": [{"time": "08:00-10:00", "track": "Maths", "task": "Limits and continuity", "done": false}]}
 ]
}
```

Then say **"list my study plans"** and **"switch to my GATE plan"**, or use the plan buttons on the Study screen.
VEDA remembers the plan you chose. Ticking a task writes `done: true` into that file (a `.bak` copy is kept).

For a single extra subject without a full plan, just say **"add a study topic, chess, 30 minutes"** instead.
