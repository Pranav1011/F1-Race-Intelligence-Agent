import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "F1 Race Intelligence Agent",
  description: "Ask questions about F1 races from 2018 to 2024 and get answers built from lap, pit and telemetry data.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark">
      <body
        className="font-sans bg-background-primary text-white antialiased"
      >
        {children}
      </body>
    </html>
  );
}
