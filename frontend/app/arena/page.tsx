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
import { SettingsModal, GameSettings } from "@/components/SettingsModal";
import { BackgroundMusic } from "@/components/game/BackgroundMusic";

const defaultGameSettings: GameSettings = {
  viewMode: ViewMode.MODERATOR,
  language: Language.ZH,
  seed: Math.floor(Math.random() * 1000),
  modelProvider: "anthropic",
  modelName: "deepseek-v4-flash",
  apiKey: "",
  baseUrl: "https://api.deepseek.com/anthropic",
  apiFormat: "anthropic_messages",
  authEnvVar: "ANTHROPIC_AUTH_TOKEN",
};

function normalizeGameSettings(raw: unknown): GameSettings {
  const data =
    raw && typeof raw === "object" ? (raw as Partial<GameSettings> & { customApiKey?: string }) : {};
  const viewMode = ViewMode.MODERATOR;
  const language = data.language === Language.EN ? Language.EN : Language.ZH;
  const seed =
    typeof data.seed === "number" && Number.isFinite(data.seed)
      ? Math.trunc(data.seed)
      : defaultGameSettings.seed;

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
    apiKey:
      typeof data.apiKey === "string"
        ? data.apiKey
        : typeof data.customApiKey === "string"
          ? data.customApiKey
          : "",
    baseUrl:
      typeof data.baseUrl === "string" && data.baseUrl.trim()
        ? data.baseUrl.replace(/\/+$/, "")
        : defaultGameSettings.baseUrl,
    apiFormat:
      typeof data.apiFormat === "string" && data.apiFormat.trim()
        ? data.apiFormat
        : defaultGameSettings.apiFormat,
    authEnvVar:
      typeof data.authEnvVar === "string" && data.authEnvVar.trim()
        ? data.authEnvVar
        : defaultGameSettings.authEnvVar,
  };
}

export default function LobbyPage() {
  const router = useRouter();

  const {
    language,
    setLanguage,
    viewMode,
    setViewMode,
    agentType,
    setAgentType,
    setGameState,
    seed,
    setSeed,
  } = useAppContext();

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
    if (agentType !== "llm") setAgentType("llm" as AgentType);
    // Sync language from settings
    if (gameSettings.language !== language) {
      setLanguage(gameSettings.language);
    }
    if (viewMode !== ViewMode.MODERATOR) {
      setViewMode(ViewMode.MODERATOR);
    }
    if (gameSettings.seed !== seed) {
      setSeed(gameSettings.seed);
    }
  }, [
    agentType,
    setAgentType,
    gameSettings.language,
    gameSettings.seed,
    language,
    seed,
    setLanguage,
    setSeed,
    setViewMode,
    viewMode,
  ]);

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
    setViewMode(ViewMode.MODERATOR);
    setSeed(normalizedSettings.seed);
  };

  const [playerCount, setPlayerCount] = useState(7);
  const mode = "ai";
  const humanSeat = 1;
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
    if (settings.apiFormat.trim()) config.api_format = settings.apiFormat.trim();
    return config;
  }

  async function handleCreateRoom() {
    setIsCreating(true);
    setError("");
    setPrepareSnapshot(null);
    try {
      const room = await createRoom({
        seed,
        playerCount,
        agentType: AgentType.LLM,
        mode,
        humanSeat,
        llmConfig: buildRoomLlmConfig(gameSettings),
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

  const roomInfoRows: RoomInfoRow[] = createdRoom
    ? [
        { label: t("room", language), value: `${createdRoom.id.slice(0, 8)}...` },
        { label: t("gameMode", language), value: t("aiVsAi", language) },
        { label: t("players", language), value: String(playerCount) },
        { label: t("agent", language), value: t("agentLlm", language) },
        {
          label: language === Language.ZH ? "模型" : "Model",
          value: gameSettings.modelName || createdRoom.llm_model || "-",
        },
      ]
    : [];

  async function handleConfirmStart() {
    if (!createdRoom) return;
    setIsStarting(true);
    setError("");
    try {
      setGameState(prepareSnapshot ?? (await prepareRoom(createdRoom.id, true)));
      router.push(`/room/${createdRoom.id}/play?mode=ai`);
    } catch (e) {
      setError(getErrorMessage(e, "启动失败"));
      setIsStarting(false);
    }
  }

  const zh = language === Language.ZH;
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
            playerCount={playerCount}
            model={gameSettings.modelName}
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
        currentSettings={gameSettings}
        onSave={handleSaveSettings}
      />
    </>
  );
}
