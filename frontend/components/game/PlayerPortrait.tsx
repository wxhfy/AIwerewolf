"use client";

import Portrait from "@/components/table/Portrait";
import { cn } from "@/lib/utils";
import { Player } from "@/types";

interface PlayerPortraitProps {
  player: Player;
  size?: "sm" | "md" | "lg" | "xl";
  isHighlighted?: boolean;
  className?: string;
}

const sizeClasses = {
  sm: "h-16 w-16",
  md: "h-24 w-24",
  lg: "h-32 w-32",
  xl: "h-48 w-48",
};

export function PlayerPortrait({ player, size = "md", isHighlighted = false, className }: PlayerPortraitProps) {
  return (
    <div
      className={cn(
        "relative shrink-0 overflow-hidden rounded-xl border border-current/20",
        sizeClasses[size],
        !player.alive && "grayscale opacity-60",
        isHighlighted && "ring-2 ring-primary ring-offset-2 ring-offset-background",
        className,
      )}
    >
      <Portrait seat={player.portraitId || player.seat} className="h-full w-full object-cover" />
    </div>
  );
}
