import { useEffect, useState } from "react";
import { Field } from "../operator-pages/controls";
const words = (s: string) =>
  s
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);
export function CommaList({
  label,
  values,
  change,
}: {
  label: string;
  values: string[];
  change: (values: string[]) => void;
}) {
  const [text, setText] = useState(values.join(", "));
  const signature = JSON.stringify(values);
  useEffect(() => {
    setText((t) =>
      JSON.stringify(words(t)) === signature ? t : values.join(", "),
    );
  }, [signature]);
  return (
    <Field label={label}>
      <input
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          change(words(e.target.value));
        }}
      />
    </Field>
  );
}
