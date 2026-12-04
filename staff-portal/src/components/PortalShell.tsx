"use client";

import Image from "next/image";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { can, useSession } from "@/lib/session";

import { SessionExpiryWarning } from "./SessionExpiryWarning";
import { Loading, Notice, SECONDARY } from "./ui";

const NAV = [
  { href: "/", label: "Dashboard", permission: "view" },
  { href: "/upload/", label: "Upload Excel", permission: "stage" },
  { href: "/drafts/", label: "Validation results", permission: "view" },
  { href: "/publish/", label: "Publish schedule", permission: "publish" },
  { href: "/versions/", label: "Version history", permission: "view" },
  { href: "/rooms/", label: "Room mapping status", permission: "view" },
] as const;

/**
 * Every signed-in page: header, sidebar, session warning, and a guard that sends
 * signed-out or expired users to sign in. Page content renders ONLY while signed in, so
 * when a session ends every screen's data is unmounted with it.
 */
export function PortalShell({ children }: { children: ReactNode }) {
  const { state, signOut } = useSession();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (state.status === "signed-out" || state.status === "expired") router.replace("/sign-in/");
  }, [state.status, router]);

  if (state.status === "loading" || state.status === "signed-out" || state.status === "expired") {
    return (
      <div className="p-10">
        <Loading label="Checking your sign-in…" />
      </div>
    );
  }
  if (state.status !== "signed-in") {
    return (
      <div className="mx-auto max-w-xl p-10">
        <Notice tone="bad" title="The staff portal is not available">
          {state.message}
        </Notice>
      </div>
    );
  }

  const { session } = state;
  const isDev = session.auth_mode === "dev-session";
  return (
    <div className="flex min-h-dvh flex-col">
      {isDev ? (
        <p className="bg-otu-orange px-4 py-1 text-center text-sm font-semibold text-otu-navy">
          DEVELOPMENT SIGN-IN: test identity, synthetic data only. Real sign-in uses Microsoft
          (Phase 7B).
        </p>
      ) : null}
      <header className="flex flex-wrap items-center gap-4 bg-otu-navy px-6 py-3 text-white">
        <Image src="/brand/ontario-tech-mark.png" alt="Ontario Tech University logo" width={96} height={106} className="h-11 w-auto" />
        <div>
          <p className="text-lg font-bold leading-tight">Ontario Tech University</p>
          <p className="text-sm">
            Test Centre <span className="text-white/60">|</span>{" "}
            <span className="font-semibold text-otu-orange">Staff Portal</span>
          </p>
        </div>
        <div className="ml-auto flex items-center gap-3 text-sm">
          <span>
            {session.display_name}
            <span className="ml-2 rounded-full bg-white/15 px-2 py-0.5">
              {session.roles.includes("ExamSchedule.Admin") ? "Admin" : "Operator"}
            </span>
          </span>
          <button type="button" onClick={() => void signOut()} className={`${SECONDARY} min-h-9 px-3 text-sm`}>
            Sign out
          </button>
        </div>
      </header>
      <div className="flex flex-1 flex-col md:flex-row">
        <nav aria-label="Staff portal" className="border-b border-otu-line bg-white md:w-64 md:border-b-0 md:border-r">
          <ul className="flex flex-wrap gap-1 p-3 md:flex-col">
            {NAV.filter((item) => can(state, item.permission)).map((item) => {
              const current = pathname === item.href || (item.href !== "/" && pathname?.startsWith(item.href));
              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    aria-current={current ? "page" : undefined}
                    className="block rounded-xl px-4 py-2.5 font-medium hover:bg-otu-sky focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-otu-blue/40 aria-[current=page]:bg-otu-navy aria-[current=page]:text-white"
                  >
                    {item.label}
                  </Link>
                </li>
              );
            })}
          </ul>
        </nav>
        <main className="flex-1 p-6 md:p-8">{children}</main>
      </div>
      <SessionExpiryWarning />
    </div>
  );
}
