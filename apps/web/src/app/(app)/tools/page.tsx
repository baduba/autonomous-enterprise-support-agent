"use client";

import { Lock, Unlock } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { Badge, RiskBadge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Empty } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api, type PolicyRule, type ToolInfo } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

export default function ToolsPage() {
  const { t } = useI18n();
  const [tools, setTools] = useState<ToolInfo[]>([]);
  const [role, setRole] = useState<string>("");
  const [policies, setPolicies] = useState<PolicyRule[]>([]);
  const [query, setQuery] = useState("");

  useEffect(() => {
    api.tools().then((payload) => {
      setTools(payload.tools);
      setRole(payload.role);
    });
    api.policies().then(setPolicies).catch(() => undefined);
  }, []);

  const filtered = useMemo(
    () =>
      tools.filter(
        (tool) =>
          tool.name.toLowerCase().includes(query.toLowerCase()) ||
          tool.description.toLowerCase().includes(query.toLowerCase()),
      ),
    [tools, query],
  );

  return (
    <div className="space-y-4">
      <PageHeader
        title={t("tools.title")}
        subtitle={t("tools.subtitle")}
        actions={<Badge variant="outline">{t("common.role")}: {role || "—"}</Badge>}
      />

      <Card>
        <CardHeader className="flex-row items-center justify-between gap-3">
          <div>
            <CardTitle>16 ferramentas</CardTitle>
            <CardDescription>
              Nenhuma ferramenta executa comandos de shell. Toda escrita passa pelo policy engine.
            </CardDescription>
          </div>
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="filtrar…"
            className="h-8 max-w-[180px] text-xs"
          />
        </CardHeader>
        <CardContent>
          {filtered.length === 0 ? (
            <Empty label={t("common.empty")} />
          ) : (
            <Table>
              <THead>
                <TR>
                  <TH>{t("common.tool")}</TH>
                  <TH>{t("common.risk")}</TH>
                  <TH>{t("tools.approvalRequired")}</TH>
                  <TH>{t("tools.allowedRoles")}</TH>
                  <TH />
                </TR>
              </THead>
              <TBody>
                {filtered.map((tool) => (
                  <TR key={tool.name}>
                    <TD>
                      <p className="font-mono text-[11px] font-medium">{tool.name}</p>
                      <p className="mt-0.5 text-[10px] text-muted-foreground">{tool.description}</p>
                    </TD>
                    <TD>
                      <RiskBadge risk={tool.risk} />
                    </TD>
                    <TD>
                      {tool.requires_approval ? (
                        <Badge variant="warning">{t("tools.approvalRequired")}</Badge>
                      ) : (
                        <span className="text-[10px] text-muted-foreground">—</span>
                      )}
                    </TD>
                    <TD>
                      <div className="flex flex-wrap gap-1">
                        {tool.allowed_roles.map((allowed) => (
                          <Badge key={allowed} variant={allowed === role ? "default" : "neutral"}>
                            {allowed}
                          </Badge>
                        ))}
                      </div>
                    </TD>
                    <TD>
                      {tool.allowed_for_caller ? (
                        <span className="flex items-center gap-1 text-[10px] text-success">
                          <Unlock className="h-3 w-3" />
                          {t("tools.youCanUse")}
                        </span>
                      ) : (
                        <span className="flex items-center gap-1 text-[10px] text-muted-foreground">
                          <Lock className="h-3 w-3" />
                          {t("tools.notAllowed")}
                        </span>
                      )}
                    </TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t("tools.rules")}</CardTitle>
          <CardDescription>{t("governance.subtitle")}</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-2 md:grid-cols-2">
          {policies.map((rule) => (
            <div key={rule.id} className="rounded-md border border-border p-2.5">
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs font-semibold">
                  <span className="font-mono text-muted-foreground">{rule.id}</span> {rule.title}
                </p>
                <Badge
                  variant={
                    rule.enforcement === "deny"
                      ? "destructive"
                      : rule.enforcement === "require_approval"
                        ? "warning"
                        : "success"
                  }
                >
                  {rule.enforcement}
                </Badge>
              </div>
              <p className="mt-1 text-[10px] leading-relaxed text-muted-foreground">{rule.description}</p>
            </div>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}
