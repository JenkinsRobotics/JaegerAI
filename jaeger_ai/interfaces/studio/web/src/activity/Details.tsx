import { useState } from "react";
import { copyText } from "../MessageActions";
import type { FileChange } from "./model";

export function Copy({
  value,
  label = "Copy",
}: {
  value: string;
  label?: string;
}) {
  const [status, setStatus] = useState("");
  return (
    <button
      type="button"
      className="activity-copy"
      aria-label={label}
      onClick={() =>
        void copyText(value).then(
          () => setStatus("Copied"),
          () => setStatus("Copy failed"),
        )
      }
    >
      {status || label}
    </button>
  );
}
export function Code({ label, value }: { label: string; value: string }) {
  return (
    <div className="activity-code">
      <header>
        <span>{label}</span>
        <Copy value={value} label={`Copy ${label.toLowerCase()}`} />
      </header>
      <pre>
        <code>{value || "(empty)"}</code>
      </pre>
    </div>
  );
}
export function FileDiff({ file }: { file: FileChange }) {
  let oldLine = 0,
    newLine = 0;
  const lines = (file.diff || "").split("\n").map((line, index) => {
    const hunk = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
    if (hunk) {
      oldLine = +hunk[1];
      newLine = +hunk[2];
    }
    const meta =
      hunk ||
      (index === 0 && line.startsWith("---")) ||
      (index === 1 && line.startsWith("+++"));
    const kind = meta
      ? "meta"
      : line.startsWith("+")
        ? "add"
        : line.startsWith("-")
          ? "remove"
          : "context";
    const before = meta || kind === "add" ? "" : oldLine++;
    const after = meta || kind === "remove" ? "" : newLine++;
    return (
      <div key={index} className={`diff-line ${kind}`}>
        <span aria-hidden="true">{before}</span>
        <span aria-hidden="true">{after}</span>
        <code>{line || " "}</code>
      </div>
    );
  });
  return (
    <details className="activity-file" open>
      <summary>
        <span>
          {file.kind === "unavailable"
            ? "File"
            : `${file.kind[0].toUpperCase()}${file.kind.slice(1)} file`}{" "}
          · {file.path}
        </span>
        {file.diff && (
          <small>
            <b className="diff-added">+{file.added}</b>{" "}
            <b className="diff-removed">−{file.removed}</b>
            {file.truncated ? " shown" : ""}
          </small>
        )}
      </summary>
      {file.diff ? (
        <>
          <div className="diff-toolbar">
            <Copy value={file.diff} label="Copy diff" />
          </div>
          <div
            className="activity-diff"
            role="region"
            aria-label={`Changes to ${file.path}`}
            tabIndex={0}
          >
            {lines}
          </div>
        </>
      ) : (
        <p>{file.note || "No text diff recorded."}</p>
      )}
      {file.truncated && (
        <p>Diff preview shortened; counts cover the displayed lines.</p>
      )}
    </details>
  );
}
