"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { getToken } from "@/lib/api";

export default function IndexPage() {
  const router = useRouter();
  useEffect(() => {
    router.replace(getToken() ? "/ops" : "/login");
  }, [router]);
  return (
    <main className="flex min-h-screen items-center justify-center">
      <p className="text-sm text-muted-foreground">…</p>
    </main>
  );
}
