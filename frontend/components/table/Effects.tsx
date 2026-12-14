import { useEffect, useId, useRef } from "react";
import { Icon } from "./Icon";
import { Role, roles, Turn, wolf } from "./model";
import { position } from "./narration";
import { chime } from "./Shell";

export function Identity({ role, close }: { role: Role; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    chime(wolf(role) ? 196 : 392);
    return () => dialog.close();
  }, [role]);
  return (
    <dialog className="identity" aria-label="你的身份" onCancel={close} ref={ref}>
      <div className="identityCard">
        <p>一号席 · {wolf(role) ? "狼人" : "好人"}阵营</p>
        <Icon name={roles[role][2]} size={78} />
        <h2>{roles[role][0]}</h2>
        <p>{roles[role][1]}</p>
        <button className="goldBtn" onClick={close}>
          开始
        </button>
      </div>
    </dialog>
  );
}

export function Flight({ event, count }: { event: Turn; count: number }) {
  const key = useId().replace(/:/g, "");
  if (!event.actor || !event.target || event.target === event.actor) return null;
  const a = position(event.actor, count),
    b = position(event.target, count);
  const x1 = a.x * 10,
    x2 = b.x * 10,
    y1 = a.y * 6 - 18,
    y2 = b.y * 6 - 18;
  const angle = Math.atan2(y2 - y1, x2 - x1);
  const endX = x2 - Math.cos(angle) * 52,
    endY = y2 - Math.sin(angle) * 52;
  return (
    <svg className="flight" viewBox="0 0 1000 600" preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <marker
          id={key}
          viewBox="0 0 16 16"
          markerWidth="5"
          markerHeight="5"
          refX="13"
          refY="8"
          orient="auto-start-reverse"
        >
          <path d="M0 0L16 8 0 16 4 8Z" fill="currentColor" />
        </marker>
      </defs>
      <path
        d={`M ${x1} ${y1} Q ${(x1 + x2) / 2 + Math.sin(angle) * 64} ${(y1 + y2) / 2 - Math.cos(angle) * 64} ${endX} ${endY}`}
        fill="none"
        stroke="currentColor"
        strokeWidth="3.6"
        pathLength="1"
        markerEnd={`url(#${key})`}
      />
    </svg>
  );
}
