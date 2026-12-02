/** skills page: owns its catalog queries and form state. */
import { useState } from 'react';
import { api } from '../api';
import type { Skill } from '../types';
import { Badge, Card, Field } from './controls';
import { useDraft, usePageControls, usePageQuery, type PageProps } from './usePageControls';
export function SkillsPage(props: PageProps) {
  const { act, setError } = props;
  const { search, matches } = usePageControls(props);
  const [skills, setSkills] = useState<Skill[]>([]);
  const [skillName, setSkillName] = useDraft('agent-skills-skillName');
  const [skillText, setSkillText] = useDraft('agent-skills-skillText');
  usePageQuery('/api/skills', setSkills, setError, 30000);
  return (
    <>
      <Card title="Add or update a personal skill">
        <div className="form-grid">
          <Field label="Skill name">
            <input
              placeholder="robot-inspection"
              value={skillName}
              onChange={(e) => setSkillName(e.target.value)}
            />
          </Field>
          <Field label="Instructions (Markdown)">
            <textarea
              rows={5}
              value={skillText}
              onChange={(e) => setSkillText(e.target.value)}
            />
          </Field>
        </div>
        <button
          className="primary"
          disabled={!skillName || !skillText}
          onClick={() =>
            act(async () => {
              await api("/api/skills", {
                name: skillName,
                content: skillText,
              });
              setSkills(await api("/api/skills"));
            }, "Skill saved. Its instructions are discoverable by the agent.")
          }
        >
          Save skill
        </button>
        <p className="dim">
          Instructions use the agent’s existing permissions. Saving a skill
          does not grant access to tools or devices.
        </p>
      </Card>
      <Card title="Installed skills">
        {search}
        {skills
          .filter((s) => matches(s.name + " " + s.description))
          .map((s) => (
            <div className="list-row" key={s.path}>
              <div>
                <strong>{s.name}</strong>
                <span>{s.description}</span>
                <small>{s.category}</small>
              </div>
              <Badge>{s.origin}</Badge>
            </div>
          ))}
      </Card>
    </>
  );
}
