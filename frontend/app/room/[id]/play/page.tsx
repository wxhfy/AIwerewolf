"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { MatchBoard } from "@/components/table/MatchBoard";
import Shell from "@/components/table/Shell";
import { useRoomStream } from "@/hooks/useRoomStream";

function Spectate({ id }: { id: string }) {
  const play = useRoomStream(id);
  return <MatchBoard id={"room." + id} play={play} />;
}

export default function GamePage() {
  const { id } = useParams<{ id: string }>();
  const mode = useSearchParams().get("mode");
  if (mode === "human")
    return (
      <Shell table>
        <main className="loading">
          <p>模型房仅支持旁观。想亲自发言、投票，可以回村入座。</p>
          <Link className="goldBtn" href="/">
            回村入座
          </Link>
        </main>
      </Shell>
    );
  return <Spectate key={id} id={id} />;
}
