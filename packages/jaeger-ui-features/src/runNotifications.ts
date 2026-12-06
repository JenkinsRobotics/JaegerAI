export function notifyRunEvent(event: string, tag: string) {
  if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
  let title: string;
  if (event === "approval.requested") {
    if (window.localStorage.getItem("jaeger.webui.approvalAlerts") === "off") return;
    title = "Jaeger needs your approval";
  } else if (event === "run.completed" || event === "scheduled.result") {
    const when = (window.localStorage.getItem("jaeger.webui.completionAlerts") ?? "Only when unfocused");
    if (when === "Never" || (when === "Only when unfocused" && document.hasFocus())) return;
    title = event === "scheduled.result" ? "A Jaeger scheduled task has an update" : "Jaeger finished your task";
  } else return;
  try {
    new Notification(title, {tag, silent: window.localStorage.getItem("jaeger.webui.sound") === "Silent"});
  } catch { /* Some hosts expose Notification but require a service worker. */ }
}
