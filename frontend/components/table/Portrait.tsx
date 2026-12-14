import Image from "next/image";
import { memo } from "react";
import cast from "./cast.json";

// Game roles are secret. Only a public persona, or the fixed local cast, selects artwork.
function Portrait({
  seat = 1,
  persona,
  className = "face",
}: {
  seat?: number;
  persona?: string;
  className?: string;
}) {
  const number = Number.isInteger(seat) && seat >= 1 && seat <= 12 ? seat : 1;
  const id = persona && Object.hasOwn(cast, persona) ? cast[persona as keyof typeof cast] : undefined;
  if (persona && !id)
    return (
      <span aria-hidden="true" className={className + " initialPortrait"}>
        {Array.from(persona)[0]}
      </span>
    );
  return (
    <Image
      className={className}
      alt=""
      src={id ? "/moon/cast/" + id + ".webp" : "/moon/portraits/" + number + ".webp"}
      width={384}
      height={384}
      unoptimized
      draggable={false}
    />
  );
}

export default memo(Portrait);
