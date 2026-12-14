import { useEffect, useId, useRef } from "react";
import { Icon } from "./Icon";
import { Role, roles, Turn, wolf } from "./model";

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
  const x1 = ((event.actor - 0.5) * 1000) / count;
  const x2 = ((event.target - 0.5) * 1000) / count;
  return (
    <svg className="flight" viewBox="0 0 1000 44" preserveAspectRatio="none" aria-hidden="true">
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
        d={`M ${x1} 33 C ${x1} 0 ${x2} 0 ${x2} 33`}
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        pathLength="1"
        markerEnd={`url(#${key})`}
      />
    </svg>
  );
}
