"use client";

import React, { useState, useEffect } from "react";
import { Language, ViewMode } from "@/types";
import { Button } from "@/components/ui/Button";

export interface GameSettings {
  viewMode: ViewMode;
  language: Language;
  seed: number;
  modelProvider: string;
  modelName: string;
  baseUrl: string;
}

export const serverPreset = { modelProvider: "", modelName: "", baseUrl: "" };

export const qwenPreset = {
  modelProvider: "siliconflow",
  modelName: "Qwen/Qwen2.5-7B-Instruct",
  baseUrl: "https://api.siliconflow.cn/v1",
};

export const deepseekPreset = {
  modelProvider: "anthropic",
  modelName: "deepseek-v4-flash",
  baseUrl: "https://api.deepseek.com/anthropic",
};

interface SettingsModalProps {
  simulation?: boolean;
  isOpen: boolean;
  onClose: () => void;
  currentSettings: GameSettings;
  onSave: (settings: GameSettings) => void;
}

export function SettingsModal({ simulation, isOpen, onClose, currentSettings, onSave }: SettingsModalProps) {
  const [language, setLanguage] = useState<Language>(currentSettings.language);
  const [seed, setSeed] = useState(currentSettings.seed);
  const [modelProvider, setModelProvider] = useState(currentSettings.modelProvider);
  const [modelName, setModelName] = useState(currentSettings.modelName);
  const [baseUrl, setBaseUrl] = useState(currentSettings.baseUrl);
  const silicon = modelProvider === qwenPreset.modelProvider;

  function changeProvider(provider: string) {
    const preset = !provider
      ? serverPreset
      : provider === qwenPreset.modelProvider
        ? qwenPreset
        : deepseekPreset;
    setModelProvider(preset.modelProvider);
    setModelName(preset.modelName);
    setBaseUrl(preset.baseUrl);
  }

  useEffect(() => {
    if (isOpen) {
      setLanguage(currentSettings.language);
      setSeed(currentSettings.seed);
      setModelProvider(currentSettings.modelProvider);
      setModelName(currentSettings.modelName);
      setBaseUrl(currentSettings.baseUrl);
    }
  }, [isOpen, currentSettings]);

  useEffect(() => {
    if (!isOpen) return;

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const handleSave = () => {
    onSave({
      viewMode: ViewMode.MODERATOR,
      language,
      seed: Number.isFinite(seed) ? Math.trunc(seed) : 7,
      ...(!modelProvider
        ? serverPreset
        : silicon
          ? qwenPreset
          : {
              modelProvider,
              modelName: modelName.trim() || deepseekPreset.modelName,
              baseUrl: baseUrl.trim().replace(/\/+$/, "") || deepseekPreset.baseUrl,
            }),
    });
    onClose();
  };

  const t = (key: string) => {
    const translations: Record<string, { zh: string; en: string }> = {
      settings: { zh: "模型房设置", en: "Room settings" },
      languageSetting: { zh: "语言", en: "Language" },
      chinese: { zh: "中文", en: "Chinese" },
      english: { zh: "English", en: "English" },

      seed: { zh: "Seed", en: "Seed" },
      seedDesc: { zh: "相同 Seed 可复现同一局配置", en: "Same seed reproduces the same setup" },
      random: { zh: "随机", en: "Random" },
      modelCall: { zh: "模型服务", en: "Model service" },
      provider: { zh: "供应商", en: "Provider" },
      modelName: { zh: "模型名称", en: "Model" },
      requestAddress: { zh: "请求地址", en: "Request Address" },
      keyHint: {
        zh: "由对局进程读取密钥。更换模型前请核对官方价格。",
        en: "The worker reads the key. Check provider pricing before switching.",
      },
      cancel: { zh: "取消", en: "Cancel" },
      save: { zh: "保存", en: "Save" },
    };
    return translations[key]?.[language] || key;
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      {/* Backdrop */}
      <div className="absolute inset-0 bg-black/70 backdrop-blur-sm" onClick={onClose} />

      {/* Modal */}
      <div
        data-testid="settings-modal"
        className="relative w-full max-w-2xl overflow-hidden rounded-card border border-border bg-cardBackground shadow-modal-strong"
      >
        {/* Header */}
        <div className="relative border-b border-border bg-background/45 px-6 py-4">
          <h2 className="text-xl font-bold text-primary flex items-center gap-2">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <circle cx="12" cy="12" r="3" />
              <path d="M12 1v6m0 6v6m-5.196-13.804l4.243 4.243m0 6.122l4.243 4.243M1 12h6m6 0h6m-13.804 5.196l4.243-4.243m0-6.122l4.243-4.243" />
            </svg>
            {t("settings")}
          </h2>
          <button
            onClick={onClose}
            className="absolute top-4 right-4 w-8 h-8 flex items-center justify-center rounded-full hover:bg-white/10 transition-colors text-text-sub/60 hover:text-text-sub"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M18 6L6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        {/* Content */}
        <div className="max-h-[calc(100dvh-205px)] space-y-6 overflow-y-auto px-6 py-6">
          {/* Language */}
          <div>
            <label className="block text-sm font-medium text-textPrimary mb-3">{t("languageSetting")}</label>
            <div className="flex gap-3">
              <button
                onClick={() => setLanguage(Language.ZH)}
                className={`flex-1 px-4 py-3 rounded-lg border transition-all ${
                  language === "zh"
                    ? "border-primary bg-primary/10 text-primary font-medium"
                    : "border-border/40 hover:border-border/60 bg-background/50 text-text-sub"
                }`}
              >
                {t("chinese")}
              </button>
              <button
                onClick={() => setLanguage(Language.EN)}
                className={`flex-1 px-4 py-3 rounded-lg border transition-all ${
                  language === "en"
                    ? "border-primary bg-primary/10 text-primary font-medium"
                    : "border-border/40 hover:border-border/60 bg-background/50 text-text-sub"
                }`}
              >
                {t("english")}
              </button>
            </div>
          </div>

          {/* Advanced */}
          <div className="space-y-3">
            <div>
              <label className="block text-sm font-medium text-textPrimary mb-1">{t("seed")}</label>
              <p className="mb-2 text-xs text-text-sub/60">{t("seedDesc")}</p>
              <div className="flex gap-2">
                <input
                  type="number"
                  value={Number.isFinite(seed) ? seed : 0}
                  onChange={(e) => setSeed(Number(e.target.value) || 0)}
                  className="h-11 min-w-0 flex-1 rounded-lg border border-border/40 bg-background/50 px-3.5 text-sm text-textPrimary outline-none transition-all focus:border-primary/60 focus:ring-2 focus:ring-primary/20"
                />
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setSeed(Math.floor(Math.random() * 1000))}
                  className="h-11"
                >
                  {t("random")}
                </Button>
              </div>
            </div>

            {simulation ? (
              <p className="text-sm text-text-sub">
                {language === "zh"
                  ? "演练使用本地模拟模型，保留原有模型偏好。"
                  : "This exercise uses a local simulation. Your model preference is preserved."}
              </p>
            ) : (
              <div className="rounded-lg border border-border/40 bg-background/35 p-4">
                <div className="mb-3 flex items-center justify-between gap-3">
                  <div>
                    <p className="text-sm font-medium text-textPrimary">{t("modelCall")}</p>
                    <p className="text-xs text-text-sub/60">{t("keyHint")}</p>
                  </div>
                </div>
                <div className="grid gap-3 md:grid-cols-2">
                  <label className="block">
                    <span className="mb-1.5 block text-xs font-medium uppercase tracking-wider text-text-sub/70">
                      {t("provider")}
                    </span>
                    <select
                      value={modelProvider}
                      onChange={(e) => changeProvider(e.target.value)}
                      className="h-11 w-full rounded-lg border border-border/40 bg-cardBackground px-3 text-sm text-textPrimary outline-none transition-all focus:border-primary/60 focus:ring-2 focus:ring-primary/20"
                    >
                      <option value="">{language === "zh" ? "跟随服务端" : "Server default"}</option>
                      <option value="siliconflow">
                        {language === "zh" ? "硅基流动 · 千问" : "SiliconFlow · Qwen"}
                      </option>
                      <option value="anthropic">DeepSeek · Anthropic API</option>
                    </select>
                  </label>
                  <label className="block">
                    <span className="mb-1.5 block text-xs font-medium uppercase tracking-wider text-text-sub/70">
                      {t("modelName")}
                    </span>
                    <input
                      readOnly={silicon || !modelProvider}
                      placeholder={modelProvider ? "" : language === "zh" ? "由服务端选择" : "Server default"}
                      value={modelName}
                      onChange={(e) => setModelName(e.target.value)}
                      className="h-11 w-full rounded-lg border border-border/40 bg-cardBackground px-3 text-sm text-textPrimary outline-none transition-all focus:border-primary/60 focus:ring-2 focus:ring-primary/20"
                    />
                  </label>
                </div>
                {modelProvider && (
                  <>
                    <label className="mt-3 block">
                      <span className="mb-1.5 block text-xs font-medium uppercase tracking-wider text-text-sub/70">
                        {t("requestAddress")}
                      </span>
                      <input
                        readOnly={silicon || !modelProvider}
                        value={baseUrl}
                        onChange={(e) => setBaseUrl(e.target.value.replace(/\/+$/, ""))}
                        placeholder="https://api.deepseek.com/anthropic"
                        className="h-11 w-full rounded-lg border border-border/40 bg-cardBackground px-3 text-sm text-textPrimary placeholder:text-text-sub/40 outline-none transition-all focus:border-primary/60 focus:ring-2 focus:ring-primary/20"
                      />
                    </label>
                    <p className="mt-3 text-xs text-text-sub">
                      {language === "zh" ? "服务端环境变量" : "Worker environment"} ·{" "}
                      {silicon ? "SILICONFLOW_API_KEY" : "ANTHROPIC_AUTH_TOKEN"}
                    </p>
                  </>
                )}
                {silicon && (
                  <a
                    className="mt-2 inline-block text-sm text-primary underline"
                    target="_blank"
                    rel="noreferrer"
                    href="https://www.siliconflow.cn/pricing"
                  >
                    {language === "zh" ? "查阅硅基流动定价与限额" : "Check SiliconFlow pricing"}
                  </a>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Footer */}
        <div className="flex justify-end gap-3 border-t border-border/40 bg-background/50 px-6 py-4">
          <Button variant="secondary" onClick={onClose}>
            {t("cancel")}
          </Button>
          <Button onClick={handleSave}>{t("save")}</Button>
        </div>
      </div>
    </div>
  );
}
