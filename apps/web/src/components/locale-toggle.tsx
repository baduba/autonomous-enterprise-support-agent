"use client";

import { Languages } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";

export function LocaleToggle() {
  const { locale, setLocale, t } = useI18n();
  return (
    <Button
      variant="outline"
      size="sm"
      aria-label={t("label.language")}
      title={t("label.language")}
      onClick={() => setLocale(locale === "pt-BR" ? "en-US" : "pt-BR")}
    >
      <Languages className="h-3.5 w-3.5" />
      {locale === "pt-BR" ? "PT" : "EN"}
    </Button>
  );
}
