import { ConsoleProvider } from "@/components/providers";
import { Sidebar } from "@/components/shell/Sidebar";
import { TopBar } from "@/components/shell/TopBar";

// AUTH: gate this layout on a signed-in Cognito user once auth lands (see lib/auth/session.ts).
export default function ConsoleLayout({ children }: LayoutProps<"/">) {
  return (
    <ConsoleProvider>
      <div className="grid min-h-full grid-cols-[minmax(0,1fr)] md:grid-cols-[236px_minmax(0,1fr)]">
        <Sidebar />
        <div className="flex min-h-screen flex-col">
          <TopBar />
          <main className="w-full max-w-[1360px] px-4 pt-[18px] pb-8 md:px-7 md:pt-6 md:pb-10">{children}</main>
        </div>
      </div>
    </ConsoleProvider>
  );
}
