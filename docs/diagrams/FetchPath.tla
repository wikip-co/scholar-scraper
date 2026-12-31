---------------------- MODULE FetchPath ----------------------
VARIABLES stage, safeTarget, checked
vars == <<stage, safeTarget, checked>>
Init == /\ stage = "start" /\ safeTarget \in BOOLEAN /\ checked = FALSE
Gate == /\ stage = "start"
        /\ stage' = IF safeTarget THEN "yes" ELSE "no"
        /\ UNCHANGED <<safeTarget, checked>>
Work == /\ stage = "yes" /\ stage' = "work"
        /\ UNCHANGED <<safeTarget, checked>>
Check == /\ stage = "work" /\ stage' = "check"
         /\ checked' \in BOOLEAN /\ UNCHANGED safeTarget
Finish == /\ stage = "check"
          /\ stage' = IF checked THEN "done" ELSE "failed"
          /\ UNCHANGED <<safeTarget, checked>>
Stop == /\ stage \in {"done", "no", "failed"} /\ UNCHANGED vars
Retry == /\ stage = "work" /\ stage' = "yes"
        /\ checked' = FALSE /\ UNCHANGED safeTarget
Next == Retry \/ Gate \/ Work \/ Check \/ Finish \/ Stop
Prerequisite == stage \in {"yes", "work", "check", "done"} => safeTarget
Completion == stage = "done" => (safeTarget /\ checked)
NoFalseSuccess == stage = "failed" => ~checked
========================================================================
