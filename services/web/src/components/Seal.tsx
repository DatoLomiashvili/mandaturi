// The signature seal: drawn from the bytes of the key thumbprint (kid), so the same key
// always produces the same seal and a different key is visibly different.

function bytesOf(kid: string): number[] {
  const bin = atob(kid.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((kid.length + 3) % 4));
  return Array.from(bin, (c) => c.charCodeAt(0));
}

export function Seal({ kid, size = 132, revoked = false, animate = false }: { kid: string; size?: number; revoked?: boolean; animate?: boolean }) {
  const b = bytesOf(kid);
  const color = revoked ? "var(--color-block)" : "var(--color-seal)";
  const ticks = Array.from({ length: 32 }, (_, i) => {
    const v = b[i % b.length] ?? 0;
    const len = 5 + (v % 9);
    const a = (i / 32) * Math.PI * 2;
    const r1 = 41;
    return { x1: 60 + Math.cos(a) * r1, y1: 60 + Math.sin(a) * r1, x2: 60 + Math.cos(a) * (r1 - len), y2: 60 + Math.sin(a) * (r1 - len) };
  });
  const petals = Array.from({ length: 6 }, (_, i) => ((b[i + 8] ?? 0) % 7) + 6);
  const id = `ring-${kid.slice(0, 8)}`;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 120 120"
      role="img"
      aria-label={revoked ? "გაუქმებული ხელმოწერა" : "ხელმოწერა"}
      className={animate ? "stamp-in" : ""}
      style={{ transform: "rotate(-8deg)" }}
    >
      <defs>
        <path id={id} d="M60,60 m-52,0 a52,52 0 1,1 104,0 a52,52 0 1,1 -104,0" />
      </defs>
      <circle cx="60" cy="60" r="58" fill="none" stroke={color} strokeWidth="1.5" />
      <circle cx="60" cy="60" r="45" fill="none" stroke={color} strokeWidth="0.8" />
      <text fontSize="7.2" fill={color} letterSpacing="0.6" fontFamily="var(--font-sans)">
        <textPath href={`#${id}`}>
          {revoked ? "გაუქმებულია" : "ხელმოწერილი მანდატი"} ✦ ES256 ✦ {kid.slice(0, 12)}
        </textPath>
      </text>
      {ticks.map((t, i) => (
        <line key={i} {...t} stroke={color} strokeWidth="1.4" strokeLinecap="round" />
      ))}
      {petals.map((r, i) => {
        const a = (i / 6) * Math.PI * 2;
        return <circle key={i} cx={60 + Math.cos(a) * 14} cy={60 + Math.sin(a) * 14} r={r / 2} fill={color} opacity={0.18 + i * 0.1} />;
      })}
      <circle cx="60" cy="60" r="7" fill={color} />
      {revoked && <line x1="18" y1="102" x2="102" y2="18" stroke="var(--color-block)" strokeWidth="4" strokeLinecap="round" />}
    </svg>
  );
}
