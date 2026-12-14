"use client";

import React, { createContext, useContext, useState, useEffect } from "react";
import { Language, ViewMode } from "@/types";

interface AppContextType {
  language: Language;
  setLanguage: (lang: Language) => void;
}

const AppContext = createContext<AppContextType | undefined>(undefined);

export function AppProvider({ children }: { children: React.ReactNode }) {
  const [language, setLanguage] = useState<Language>(Language.ZH);
  // 从 URL 恢复状态
  useEffect(() => {
    if (typeof window !== "undefined") {
      const savedSettings = localStorage.getItem("gameSettings");
      if (savedSettings) {
        try {
          const parsed = JSON.parse(savedSettings) as { language?: string; viewMode?: string; seed?: number };
          if (parsed.language === Language.EN || parsed.language === Language.ZH) {
            setLanguage(parsed.language);
          }

          // Older releases persisted unused browser credentials. Only the worker needs a key.
          for (const field of ["apiKey", "customApiKey"]) Reflect.deleteProperty(parsed, field);
          localStorage.setItem("gameSettings", JSON.stringify({ ...parsed, viewMode: ViewMode.MODERATOR }));
        } catch {
          // Ignore stale settings; individual pages still provide defaults.
        }
      }
      const params = new URLSearchParams(window.location.search);
      const langParam = params.get("lang");

      if (langParam === "en" || langParam === "zh") {
        setLanguage(langParam as Language);
      }
      // Ignore stale agent_type query parameters from pre-Harness links.
    }
  }, []);

  return <AppContext.Provider value={{ language, setLanguage }}>{children}</AppContext.Provider>;
}

export function useAppContext() {
  const context = useContext(AppContext);
  if (!context) {
    throw new Error("useAppContext must be used within an AppProvider");
  }
  return context;
}
