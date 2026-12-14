"use client";

import { useParams } from "next/navigation";
import { MatchBoard } from "@/components/table/MatchBoard";
import { useTable } from "@/components/table/useTable";

function LocalGame({ id }: { id: string }) {
  const play = useTable(id);
  return <MatchBoard id={id} play={play} />;
}

export default function TablePage() {
  const { id } = useParams<{ id: string }>();
  return <LocalGame key={id} id={id} />;
}
