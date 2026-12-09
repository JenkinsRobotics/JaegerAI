import { useState } from "react";
import { api } from "../api";
export type Delivery = {
  id: string;
  status: string;
  purpose: string;
  error: string;
  created: number;
};
export function DeliveryReceipts({ deliveries }: { deliveries: Delivery[] }) {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [checked, setChecked] = useState<string[]>([]);
  const [notice, setNotice] = useState("");
  return (
    <details>
      <summary>Recent deliveries ({deliveries.length})</summary>
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {deliveries.map((row) => (
        <div key={row.id}>
          <p>
            {row.purpose} · {row.status}
            {row.error && ` · ${row.error}`}
          </p>
          {row.purpose === "reply" && row.status === "uncertain" && (
            <>
              <label>
                <input
                  type="checkbox"
                  checked={checked.includes(row.id)}
                  onChange={(e) =>
                    setChecked((v) =>
                      e.target.checked
                        ? [...v, row.id]
                        : v.filter((id) => id !== row.id),
                    )
                  }
                />{" "}
                I checked the conversation; retrying may send a duplicate.
              </label>
              <button
                disabled={busy || !checked.includes(row.id)}
                onClick={async () => {
                  setBusy(true);
                  setError("");
                  setNotice("");
                  try {
                    await api("/api/work/delivery/retry", {
                      id: row.id,
                      acknowledge_duplicate_risk: true,
                    });
                    setChecked((v) => v.filter((id) => id !== row.id));
                    setNotice("Retry queued.");
                  } catch (e) {
                    setError(String(e));
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                Retry saved reply
              </button>
            </>
          )}
        </div>
      ))}
    </details>
  );
}
