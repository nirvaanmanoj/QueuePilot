import { useWorkers } from "../api/hooks";
import { nobodyFor, ROLE_NAME } from "../lib/words";
import { FIELD } from "./ui";

/** "" = anyone, "role:writer" or "worker:Ana". */
export type Who = string;

export const toTarget = (who: Who): { role?: string; assigned_worker?: string } => {
  const [kind, ...rest] = who.split(":");
  const name = rest.join(":");
  return kind === "role" ? { role: name } : kind === "worker" ? { assigned_worker: name } : {};
};

export const fromJob = (job: { role: string | null; assigned_worker: string | null }): Who =>
  job.assigned_worker ? `worker:${job.assigned_worker}` : job.role ? `role:${job.role}` : "";

export function WhoPicker({ value, onChange, id, warn = true }: {
  value: Who;
  onChange: (who: Who) => void;
  id: string;
  warn?: boolean;
}) {
  const { data } = useWorkers();
  const { role = null, assigned_worker = null } = toTarget(value);
  const names = data?.workers.map((w) => w.worker_id) ?? [];
  const warning = nobodyFor({ role, assigned_worker }, data);
  return (
    <>
      <select id={id} className={FIELD} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Anyone who's free</option>
        <optgroup label="A role">
          {Object.entries(ROLE_NAME).map(([key, label]) => <option key={key} value={`role:${key}`}>{label}</option>)}
        </optgroup>
        <optgroup label="One worker">
          {data?.workers.map((w) => (
            <option key={w.worker_id} value={`worker:${w.worker_id}`}>
              {w.worker_id} ({w.roles.map((r) => (ROLE_NAME[r] ?? r).toLowerCase()).join(", ")})
            </option>
          ))}
          {assigned_worker && !names.includes(assigned_worker) && (
            <option value={value}>{assigned_worker} (not running)</option>
          )}
        </optgroup>
      </select>
      {warn && warning && <p role="status" className="mt-1.5 text-warn">{warning}</p>}
    </>
  );
}
