/** Знак: линия передаёт эстафету следующей. */
export function Mark({ size = 20 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden>
      <path d="M6 20h24" stroke="var(--color-accent)" strokeOpacity=".5" strokeWidth="9" strokeLinecap="round" />
      <path d="M22 44h36" stroke="var(--color-accent)" strokeWidth="9" strokeLinecap="round" />
      <path d="M30 20c13 0 9 24-8 24" fill="none" stroke="#a5b4fc" strokeWidth="9" strokeLinecap="round" />
    </svg>
  );
}
