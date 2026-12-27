import { useId } from "react";

import { cn } from "@/lib/utils";

// The Azarvis mark: an "A" whose crossbar is a voice.
// Same drawing as src/app/icon.svg; inline so it needs no request and stays sharp at any size.
export function AzarvisMark({ className }: { className?: string }) {
  const id = useId().replace(/:/g, "");
  return (
    <svg viewBox="0 0 64 64" className={cn("size-8 shrink-0", className)} aria-hidden="true">
      <defs>
        <linearGradient id={`${id}t`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#0bb8e6" />
          <stop offset=".55" stopColor="#3f63f2" />
          <stop offset="1" stopColor="#7a35e8" />
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="15" fill={`url(#${id}t)`} />
      <path
        d="M14.5 50.5 L28.6 16.4 Q32 9.6 35.4 16.4 L49.5 50.5"
        fill="none"
        stroke="#fff"
        strokeWidth="7"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="M25.6 41.5v3 M32 34.5v17 M38.4 41.5v3" fill="none" stroke="#fff" strokeWidth="4" strokeLinecap="round" />
    </svg>
  );
}

/** Mark + "Azarvis" wordmark, for headers. */
export function AzarvisLogo({ className, markClassName }: { className?: string; markClassName?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <AzarvisMark className={markClassName} />
      <span className="font-display text-xl font-bold tracking-[-0.035em] text-foreground sm:text-2xl">Azarvis</span>
    </span>
  );
}
