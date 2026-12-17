"use client";

import { useEffect, useState } from "react";
import { apiUrl } from "@/lib/api";

export interface MatchAnalysis {
  match_id: string;
  match_status: string;
  job: { status: string; attempts: number; max_attempts: number; retry_at: string | null };
  decision_count: number;
  evaluated_decision_count: number;
  evaluator_versions?: Record<string, number>;
  scoring_tiers: Record<string, number>;
  learning_status: string;
  learning_block_reason?: string | null;
  trace_gaps: number;
  fallback_count: number;
  strategy_counts: Record<string, number>;
  interactions?: {
    model_actions: number;
    policy_changes: number;
    speech_rewrites: number;
    reply_repairs: number;
    night_choices: number;
    proposals_seen: number;
    proposal_matches: number;
    replies: number;
    replies_with_vote: number;
    replies_with_stance: number;
    votes_matching_stance: number;
    reply_ballots?: {
      day: number; speaker: number; asker: number; before: number | null;
      after: number | null; executed: number; pk: boolean;
    }[];
    vote_changes: { day: number; seat: number; original: number; executed: number; pk: boolean }[];
  } | null;
  debate_phases?: Record<string, {
    speech_turns: number;
    eligible_turns: number;
    evidence_checked?: number;
    evidence_passed?: number;
    evidence_rejections?: Record<string, number>;
    bystander_turns?: number;
    skill_loads: number;
    scored_turns: number;
    challenges: number;
    replies: number;
    mean_dialogue_score: number | null;
  }>;
  debate_quality: {
    scored_turns: number;
    challenges: number;
    replies: number;
    anchored_challenges: number;
    direct_replies: number;
    updated_replies: number;
    mean_score: number;
    mean_challenge_score: number;
    mean_reply_score: number;
    challenge_skill_loads: number;
    skill_scored_turns: number;
    skill_mean_score: number;
    other_dialogue_mean_score: number;
  };
}

export type PlayerScore = { seat: number; name: string; isAi: boolean; score: number };

export interface ReviewStatus {
  game_id?: string;
  status: "idle" | "pending" | "ready" | "error";
  hasHtml: boolean;
  hasMarkdown: boolean;
  scoreVersion?: string | null;
  playerScores?: PlayerScore[];
  publishAllowed?: boolean;
  grade?: string | null;
  score?: number | null;
  publishedAt?: string | null;
}

const idle: ReviewStatus = { status: "idle", hasHtml: false, hasMarkdown: false };

export function useReviewStatus(
  gameId: string | null | undefined,
  options: { enabled?: boolean; pollIntervalMs?: number } = {},
) {
  const enabled = options.enabled ?? Boolean(gameId);
  const pollIntervalMs = options.pollIntervalMs ?? 3000;
  const [status, setStatus] = useState<ReviewStatus>(idle);
  const [analysis, setAnalysis] = useState<MatchAnalysis | null>(null);
  const [isLoading, setIsLoading] = useState(Boolean(enabled && gameId));
  const [isChecking, setIsChecking] = useState(false);
  const [error, setError] = useState("");
  const [pollCount, setPollCount] = useState(0);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let errors = 0;
    let attempts = 0;
    setStatus(idle);
    setError("");
    setAnalysis(null);
    setIsLoading(Boolean(enabled && gameId));
    setIsChecking(false);
    setPollCount(0);
    if (!enabled || !gameId) return;

    async function probe() {
      setIsChecking(true);
      let finished = false;
      // Slow reviews can take several minutes. Keep the request cap while spacing out later probes.
      let delay = pollIntervalMs * (attempts < 10 ? 1 : attempts < 30 ? 2 : 5);
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(12000)]);
      try {
        const [review, summary] = await Promise.all([
          fetch(apiUrl(`/api/games/${gameId}/reviews/status`), { signal, cache: "no-store" }),
          fetch(apiUrl(`/api/v1/matches/${gameId}/analysis`), { signal, cache: "no-store" }),
        ]);
        if (summary.status === 404) {
          finished = true;
          throw new Error("missing");
        }
        for (const res of [review, summary]) {
          if (res.status === 429) {
            const value = res.headers.get("Retry-After");
            if (value) {
              const ms = /^\d+$/.test(value) ? Number(value) * 1000 : Date.parse(value) - Date.now();
              if (Number.isFinite(ms)) delay = Math.max(delay, ms);
            }
          }
        }
        if (!review.ok) throw new Error("unavailable");
        const payload: ReviewStatus = await review.json();
        const next: MatchAnalysis | null = summary.ok ? await summary.json() : null;
        if (controller.signal.aborted) return;
        const ready = Boolean(payload.hasHtml || payload.hasMarkdown);
        const failed = next?.job.status === "failed" || next?.match_status === "failed";
        setStatus({ ...payload, status: ready ? "ready" : failed ? "error" : "pending" });
        if (next) setAnalysis(next);
        if (!next) throw new Error("unavailable");
        setError(failed ? "failed" : "");
        errors = 0;
        finished = failed || (ready && ["completed", "not_scheduled"].includes(next.job.status));
      } catch {
        if (controller.signal.aborted) return;
        setError(finished ? "missing" : "unavailable");
        delay = Math.max(delay, Math.min(30000, 1000 * 2 ** ++errors));
        if (errors >= 6) finished = true;
      } finally {
        if (!controller.signal.aborted) {
          setIsLoading(false);
          setIsChecking(false);
          if (!finished && ++attempts < 120) {
            timer = setTimeout(() => {
              setPollCount(attempts);
              void probe();
            }, delay);
          } else if (!finished) setError("waiting");
        }
      }
    }
    void probe();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [enabled, gameId, pollIntervalMs, revision]);

  return {
    status,
    analysis,
    isLoading,
    isChecking,
    error,
    pollCount,
    isReady: status.status === "ready",
    refresh: () => setRevision((n) => n + 1),
  };
}
