// Logo D from the brandbook: the brackets are the mandate's limits, the dot is the agent
// acting inside them. The dot takes the colour of the latest verdict.

export type Verdict = "allow" | "ask" | "block";

const DOT: Record<Verdict, string> = {
  allow: "var(--color-allow)",
  ask: "var(--color-ask)",
  block: "var(--color-block)",
};

export function Logo({ size = 40, verdict = "allow", tone = "dark" }: { size?: number; verdict?: Verdict; tone?: "dark" | "light" }) {
  const bg = tone === "dark" ? "var(--color-ink)" : "#ffffff";
  const fg = tone === "dark" ? "#ffffff" : "var(--color-ink)";
  return (
    <svg width={size} height={size} viewBox="0 0 96 96" role="img" aria-label="მანდატურის ნიშანი">
      <rect width="96" height="96" rx="24" fill={bg} />
      <path d="M39 25H31Q25 25 25 31V65Q25 71 31 71H39" fill="none" stroke={fg} strokeWidth="6.5" strokeLinecap="round" />
      <path d="M57 25H65Q71 25 71 31V65Q71 71 65 71H57" fill="none" stroke={fg} strokeWidth="6.5" strokeLinecap="round" />
      <circle className="logo-dot" cx="48" cy="48" r="8" fill={DOT[verdict]} />
    </svg>
  );
}
