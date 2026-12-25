"""Exercise list of the synthetic lifter. Ids start with "demo-" so they can never be mistaken for Hevy's."""
from ..contracts import ExerciseTemplate
from ..intelligence.lifts import classify

_ROWS = """
squat|Squat (Barbell)|quadriceps|barbell|glutes,hamstrings
pause-squat|Pause Squat (Barbell)|quadriceps|barbell|glutes
front-squat|Front Squat (Barbell)|quadriceps|barbell|glutes
box-squat|Box Squat (Barbell)|quadriceps|barbell|glutes,hamstrings
bench|Bench Press (Barbell)|chest|barbell|triceps,shoulders
pause-bench|Pause Bench Press (Barbell)|chest|barbell|triceps,shoulders
close-bench|Bench Press - Close Grip (Barbell)|triceps|barbell|chest
incline-bench|Incline Bench Press (Barbell)|chest|barbell|shoulders
deadlift|Deadlift (Barbell)|glutes|barbell|hamstrings,lower_back
deficit-deadlift|Deficit Deadlift (Barbell)|glutes|barbell|hamstrings
pause-deadlift|Pause Deadlift (Barbell)|glutes|barbell|hamstrings
rdl|Romanian Deadlift (Barbell)|hamstrings|barbell|glutes
leg-press|Leg Press (Machine)|quadriceps|machine|glutes
leg-curl|Lying Leg Curl (Machine)|hamstrings|machine|
split-squat|Bulgarian Split Squat (Dumbbell)|quadriceps|dumbbell|glutes
row|Bent Over Row (Barbell)|upper_back|barbell|lats
pulldown|Lat Pulldown (Cable)|lats|machine|biceps
press|Overhead Press (Barbell)|shoulders|barbell|triceps
triceps|Triceps Pushdown (Cable)|triceps|machine|
curl|Bicep Curl (Dumbbell)|biceps|dumbbell|
plank|Plank|abdominals|none|
back-extension|Back Extension (Weighted Hyperextension)|lower_back|other|glutes
"""


def _template(row: str) -> ExerciseTemplate:
    slug, title, muscle, equipment, secondary = row.split("|")
    template = ExerciseTemplate(
        id=f"demo-{slug}", title=title, type="duration" if slug == "plank" else "weight_reps", primary_muscle=muscle,
        secondary_muscles=[m for m in secondary.split(",") if m], equipment=equipment)
    return template.model_copy(update={"lift": classify(template)})


TEMPLATES = [_template(row) for row in _ROWS.strip().splitlines()]
TITLES = {t.id: t.title for t in TEMPLATES}
