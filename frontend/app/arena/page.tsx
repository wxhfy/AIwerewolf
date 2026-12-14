"use client";

import { useState, useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Icon } from "@/components/table/Icon";
import "@/components/table/moon.css";
import "./arena.css";
import { useAppContext } from "@/context/AppContext";
import {
  Language,
  AgentType,
  PrepareSnapshot,
  RoomInfoRow,
  RoomLlmConfig,
  RoomRecord,
  ViewMode,
} from "@/types";
import { createRoom, prepareRoom } from "@/lib/gameApi";
import { t } from "@/lib/i18n";
import { LobbyConfigCard } from "@/components/game/LobbyConfigCard";
import { PrepareModal } from "@/components/game/PrepareModal";
import { SettingsModal, GameSettings, serverPreset, qwenPreset } from "@/components/SettingsModal";
import { BackgroundMusic } from "@/components/game/BackgroundMusic";

const defaultGameSettings: GameSettings = {
  viewMode: ViewMode.MODERATOR,
  language: Language.ZH,
  seed: Math.floor(Math.random() * 1000),
  ...serverPreset,
};

function normalizeGameSettings(raw: unknown): GameSettings {
  const data = raw && typeof raw === "object" ? (raw as Partial<GameSettings>) : {};
  const viewMode = ViewMode.MODERATOR;
  const language = data.language === Language.EN ? Language.EN : Language.ZH;
  const seed =
    typeof data.seed === "number" && Number.isFinite(data.seed)
      ? Math.trunc(data.seed)
      : defaultGameSettings.seed;

  if (!data.modelProvider) return { viewMode, language, seed, ...serverPreset };
  if (data.modelProvider === "siliconflow") return { viewMode, language, seed, ...qwenPreset };
  return {
    viewMode,
    language,
    seed,
    modelProvider:
      typeof data.modelProvider === "string" && data.modelProvider.trim()
        ? data.modelProvider
        : defaultGameSettings.modelProvider,
    modelName:
      typeof data.modelName === "string" && data.modelName.trim()
        ? data.modelName
        : defaultGameSettings.modelName,
    baseUrl:
      typeof data.baseUrl === "string" && data.baseUrl.trim()
        ? data.baseUrl.replace(/\/+$/, "")
        : defaultGameSettings.baseUrl,
  };
}

export default function LobbyPage() {
  const router = useRouter();

  const { language, setLanguage } = useAppContext();

  // Settings state
  const [showSettings, setShowSettings] = useState(false);
  const [gameSettings, setGameSettings] = useState<GameSettings>(() => {
    let settings = defaultGameSettings;
    if (typeof window !== "undefined") {
      const saved = localStorage.getItem("gameSettings");
      if (saved) {
        try {
          settings = normalizeGameSettings(JSON.parse(saved));
        } catch {
          settings = defaultGameSettings;
        }
      }
      const langParam = new URLSearchParams(window.location.search).get("lang");
      if (langParam === Language.EN || langParam === Language.ZH) {
        settings = { ...settings, language: langParam };
      }
    }
    return settings;
  });

  useEffect(() => {
    setLanguage(gameSettings.language);
  }, [gameSettings.language, setLanguage]);

  function persistGameSettings(newSettings: GameSettings) {
    setGameSettings(newSettings);
    if (typeof window !== "undefined") {
      localStorage.setItem("gameSettings", JSON.stringify(newSettings));
    }
  }

  const handleSaveSettings = (newSettings: GameSettings) => {
    const normalizedSettings = normalizeGameSettings(newSettings);
    persistGameSettings(normalizedSettings);
    setLanguage(normalizedSettings.language);
  };

  const [playerCount, setPlayerCount] = useState(7);
  const mode = "ai";
  const humanSeat = 1;
  const [simulation, setSimulation] = useState(false);
  const [localPreview, setLocalPreview] = useState<boolean | "loading" | "error">("loading");
  useEffect(() => {
    if (localPreview !== "loading") return;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    let disposed = false;
    void fetch("/api/v1/system/capabilities", { signal: controller.signal, cache: "no-store" })
      .then(async (response) => {
        if (!response.ok) throw new Error();
        const { execution } = await response.json();
        if (!execution) throw new Error();
        if (!disposed) {
          setSimulation(execution.simulation === true);
          setLocalPreview(execution.local_preview === true);
        }
      })
      .catch(() => {
        if (!disposed) setLocalPreview("error");
      })
      .finally(() => clearTimeout(timer));
    return () => {
      disposed = true;
      clearTimeout(timer);
      controller.abort();
    };
  }, [localPreview]);
  const [isCreating, setIsCreating] = useState(false);
  const [error, setError] = useState("");

  const [showModal, setShowModal] = useState(false);
  const [createdRoom, setCreatedRoom] = useState<RoomRecord | null>(null);
  const [prepareSnapshot, setPrepareSnapshot] = useState<PrepareSnapshot | null>(null);
  const [isStarting, setIsStarting] = useState(false);

  function getErrorMessage(error: unknown, fallback: string) {
    return error instanceof Error && error.message === "requestTimeout"
      ? t("requestTimeout", language)
      : error instanceof Error
        ? error.message
        : fallback;
  }

  function buildRoomLlmConfig(settings: GameSettings): RoomLlmConfig | undefined {
    const config: RoomLlmConfig = {};
    const provider = settings.modelProvider.trim();
    const model = settings.modelName.trim();
    const baseUrl = settings.baseUrl.trim().replace(/\/+$/, "");
    if (!provider && !model && !baseUrl) return undefined;
    if (provider) config.provider = provider;
    if (model) config.model = model;
    if (baseUrl) config.base_url = baseUrl;
    if (provider === "anthropic") config.api_format = "anthropic_messages";
    return config;
  }

  async function handleCreateRoom() {
    setIsCreating(true);
    setError("");
    setPrepareSnapshot(null);
    try {
      const room = await createRoom({
        seed: gameSettings.seed,
        playerCount,
        agentType: AgentType.LLM,
        mode,
        humanSeat,
        llmConfig: simulation ? undefined : buildRoomLlmConfig(gameSettings),
      });
      setCreatedRoom(room);
      setPrepareSnapshot(await prepareRoom(room.id, true));
      setShowModal(true);
    } catch (e) {
      setError(getErrorMessage(e, "创建房间失败"));
    } finally {
      setIsCreating(false);
    }
  }

  const zh = language === Language.ZH;
  const modelName = simulation ? (zh ? "本地模拟模型" : "Local simulation") : gameSettings.modelName;
  const roomInfoRows: RoomInfoRow[] = createdRoom
    ? [
        { label: t("room", language), value: `${createdRoom.id.slice(0, 8)}...` },
        { label: t("gameMode", language), value: t("aiVsAi", language) },
        { label: t("players", language), value: String(playerCount) },
        { label: t("agent", language), value: t("agentLlm", language) },
        {
          label: language === Language.ZH ? "模型" : "Model",
          value:
            modelName ||
            createdRoom.llm_model ||
            (language === Language.ZH ? "服务端默认" : "Server default"),
        },
      ]
    : [];

  function handleConfirmStart() {
    if (!createdRoom || !prepareSnapshot) return;
    setIsStarting(true);
    router.push(`/room/${createdRoom.id}/play?mode=ai`);
  }

  return (
    <>
      <div className="moonApp arenaLobby">
        <div className="valley" aria-hidden="true">
          <div className="mist" />
        </div>
        <header className="wrap topRow">
          <Link href="/" className="navBack">
            <Icon name="back" size={20} />
            {zh ? "回村" : "Village"}
          </Link>
          <nav>
            <Link href="/personas">{zh ? "角色库" : "Personas"}</Link>
            <button data-testid="open-settings-button" onClick={() => setShowSettings(true)}>
              {zh ? "设置" : "Settings"}
            </button>
          </nav>
        </header>
        <main className="wrap lobbyBody">
          <LobbyConfigCard
            language={language}
            localPreview={localPreview}
            retry={() => setLocalPreview("loading")}
            playerCount={playerCount}
            simulation={simulation}
            model={modelName}
            isCreating={isCreating}
            error={showModal ? "" : error}
            onPlayerCountChange={setPlayerCount}
            onCreateRoom={handleCreateRoom}
          />
        </main>
      </div>
      <BackgroundMusic language={language} placement="bottom-right" />
      {/* ── Prepare modal ───────────────────────────────────────── */}
      {showModal && createdRoom && (
        <PrepareModal
          language={language}
          roomInfoRows={roomInfoRows}
          mode={mode}
          prepareSnapshot={prepareSnapshot}
          playerCount={playerCount}
          humanSeat={humanSeat}
          error={error}
          isStarting={isStarting}
          onClose={() => {
            setShowModal(false);
            setError("");
          }}
          onConfirm={handleConfirmStart}
        />
      )}

      {/* ── Settings modal ──────────────────────────────────────── */}
      <SettingsModal
        isOpen={showSettings}
        onClose={() => setShowSettings(false)}
        simulation={simulation}
        currentSettings={gameSettings}
        onSave={handleSaveSettings}
      />
    </>
  );
}
