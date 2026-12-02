import { Code, FileDiff } from "./Details";
import {
  command,
  duration,
  object,
  path,
  resultObject,
  text,
  type ToolStep,
} from "./model";

export function ToolRow({ step }: { step: ToolStep }) {
  const result = resultObject(step),
    cmd = command(step),
    filePath = path(step);
  const label = cmd
    ? `Command · ${cmd.split("\n")[0]}`
    : `Tool · ${step.name}${filePath ? ` · ${filePath}` : ""}`;
  const hasOutput = "stdout" in result || "stderr" in result;
  return (
    <details className="activity-step activity-tool" data-status={step.status}>
      <summary>
        <span className="activity-step-icon" aria-hidden="true">
          {cmd ? "›_" : step.files.length ? "±" : "◇"}
        </span>
        <span title={label}>{label}</span>
        <small>
          {step.status} {duration(step.elapsed)}
        </small>
      </summary>
      <div className="activity-tool-body">
        <div className="activity-meta">
          <span>{step.name}</span>
          {step.helper && (
            <span title={step.helper}>Helper {step.helper.slice(0, 8)}</span>
          )}
          {step.at && (
            <time dateTime={new Date(step.at * 1000).toISOString()}>
              {new Date(step.at * 1000).toLocaleTimeString()}
            </time>
          )}
        </div>
        {cmd && <Code label="Command" value={cmd} />}
        {object(step.args).cwd && (
          <p>Working directory: {String(object(step.args).cwd)}</p>
        )}
        {"exit_code" in result && (
          <p className="activity-exit">
            Exit code <b>{String(result.exit_code)}</b>
            {result.timed_out ? " · Timed out" : ""}
            {result.interrupted ? " · Interrupted" : ""}
          </p>
        )}
        {hasOutput && (
          <>
            <Code label="Standard output" value={text(result.stdout)} />
            {result.stderr && (
              <Code label="Standard error" value={text(result.stderr)} />
            )}
          </>
        )}
        {result.error && <p className="activity-error">{text(result.error)}</p>}
        {!hasOutput &&
          !step.files.length &&
          step.result != null &&
          !result.error && <Code label="Result" value={text(step.result)} />}
        {result.duplicate_of && (
          <p>
            Reused the identical call’s result. This command was not executed
            twice.
          </p>
        )}
        {step.files.map((file, index) => (
          <FileDiff key={`${file.path}-${index}`} file={file} />
        ))}
        {step.status === "unconfirmed" && (
          <p>No completion record is available for this call.</p>
        )}
        <details className="activity-raw">
          <summary>Arguments & result</summary>
          <Code label="Arguments" value={text(step.args)} />
          <Code label="Result" value={text(step.result)} />
        </details>
      </div>
    </details>
  );
}
