// The library as a list: one row per pack, with columns that sort.
import { cardUrl, type Shelf, type Sort } from "../../packs.ts";

const COLUMNS: { by: Sort["by"]; label: string }[] = [
  { by: "name", label: "Name" },
  { by: "version", label: "Version" },
  { by: "looks", label: "Looks" },
];

export function PackList({
  packs,
  chosen,
  worn,
  sort,
  onSort,
  onChoose,
  onOpen,
}: {
  packs: Shelf[];
  chosen: string;
  worn: string;
  sort: Sort;
  onSort: (s: Sort) => void;
  onChoose: (pack: string) => void;
  onOpen: (pack: string) => void;
}) {
  return (
    <table className="pack-list">
      <thead>
        <tr>
          {COLUMNS.map((c) => (
            <th
              key={c.by}
              aria-sort={
                sort.by === c.by
                  ? sort.down
                    ? "descending"
                    : "ascending"
                  : undefined
              }
            >
              <button
                onClick={() =>
                  onSort({ by: c.by, down: sort.by === c.by && !sort.down })
                }
              >
                {c.label}
                {sort.by === c.by ? (sort.down ? " ↓" : " ↑") : ""}
              </button>
            </th>
          ))}
          <th>Kinds</th>
          <th>Author</th>
          <th>Character</th>
        </tr>
      </thead>
      <tbody>
        {packs.map((p) => (
          <tr
            key={p.pack}
            aria-selected={chosen === p.pack}
            onClick={() => onChoose(p.pack)}
          >
            <td>
              <button
                className="pack-name"
                onClick={(e) => {
                  e.stopPropagation();
                  onChoose(p.pack);
                }}
              >
                <span className="pack-thumb">
                  {p.card ? (
                    <img src={cardUrl(p)} alt="" loading="lazy" />
                  ) : null}
                </span>
                <span>
                  <b>{p.name}</b>
                  <small>
                    {worn.split("/")[0] === p.pack ? "Active · " : ""}
                    {p.pack}
                  </small>
                </span>
              </button>
            </td>
            <td>{p.version || "—"}</td>
            <td>{p.looks.length}</td>
            <td>
              {[...new Set(p.looks.map((l) => l.adapter).filter(Boolean))].join(
                ", ",
              ) || "—"}
            </td>
            <td>{p.author || "—"}</td>
            <td>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  onOpen(p.pack);
                }}
              >
                Open
              </button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
