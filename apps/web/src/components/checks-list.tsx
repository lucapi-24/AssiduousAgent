import { humanise } from "@/lib/format";
import type { Check, Issue } from "@/lib/types";

import { Badge } from "./ui";

export function ChecksList({ checks }: { checks: Check[] }) {
  const failed = checks.filter((c) => !c.passed);
  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm">
        <Badge tone={failed.length ? "bad" : "good"}>
          {checks.length - failed.length}/{checks.length} checks passed
        </Badge>
      </p>
      {failed.length > 0 && (
        <ul aria-label="Failed checks" className="flex flex-col gap-1 text-sm">
          {failed.map((c, i) => (
            <li key={`${c.name}-${i}`} className="text-red-700">
              {humanise(c.name)}: {c.detail}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const TONE = { error: "bad", warning: "warn", info: "neutral" } as const;

export function IssuesList({ issues }: { issues: Issue[] }) {
  if (issues.length === 0) return null;
  const order = { error: 0, warning: 1, info: 2 };
  const sorted = [...issues].sort((a, b) => order[a.severity] - order[b.severity]);
  const withPeriod = sorted.some((issue) => issue.period);
  const columns = withPeriod ? "grid-cols-[4.5rem_4.5rem_1fr]" : "grid-cols-[4.5rem_1fr]";
  return (
    <ul aria-label="Issues for review" className="flex flex-col gap-1.5 text-sm">
      {sorted.map((issue, i) => (
        <li key={i} className={`grid items-baseline gap-x-3 ${columns}`}>
          <span>
            <Badge tone={TONE[issue.severity]}>{issue.severity}</Badge>
          </span>
          {withPeriod && (
            <span className="font-medium whitespace-nowrap">{issue.period ?? ""}</span>
          )}
          <span className="min-w-0">{issue.message}</span>
        </li>
      ))}
    </ul>
  );
}
