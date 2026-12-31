export const state = ({stage}) => ({
  "start": "Inspect URL",
  "no": "Reject target",
  "yes": "Allow target",
  "work": "Call backend",
  "check": "Receive page",
  "done": "Response available",
  "failed": "Check unsuccessful"
})[stage];
export const group = ({stage}) => stage === "done" ? "Complete" :
  ["no","failed"].includes(stage) ? "Other path" : "In progress";
export const colors = {"In progress":"blue","Other path":"orange",Complete:"teal"};
export const step = (action, from, to) => ({
  Retry: "Backend unavailable",
  Gate: to.safeTarget ? "safeTarget" : "otherwise",
  Work: "proceed", Check: "check result",
  Finish: to.checked ? "pass" : "fail", Stop: "end",
})[action];
