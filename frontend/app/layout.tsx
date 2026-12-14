import type { Metadata } from "next";
import "./globals.css";
import { AppProvider } from "@/context/AppContext";
import { HtmlLang } from "@/components/ui/HtmlLang";

export const metadata: Metadata = {
  title: "月下狼影 · AI 狼人杀",
  description: "与 AI 同桌推理，观战、回看每一轮发言与投票。",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN">
      <body className="min-h-screen" suppressHydrationWarning>
        <AppProvider>
          <HtmlLang />
          {children}
        </AppProvider>
      </body>
    </html>
  );
}
