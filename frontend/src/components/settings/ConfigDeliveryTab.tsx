import { useCallback, useEffect, useState } from "react";
import { Router } from "lucide-react";
import { Link } from "react-router-dom";
import {
  ApiError,
  getSecuritySettings,
  updateSecuritySettings,
} from "@/api/client";
import RouteResultsPanel from "@/components/settings/RouteResultsPanel";
import PortalAppLinksCard from "@/components/settings/PortalAppLinksCard";
import SettingsAlert from "@/components/settings/SettingsAlert";
import {
  SettingsCard as Card,
  SettingsCardContent as CardContent,
  SettingsCardDescription as CardDescription,
  SettingsCardHeader as CardHeader,
  SettingsCardTitle as CardTitle,
} from "@/components/settings/SettingsCard";
import Spinner from "@/components/ui/Spinner";
import { InlineProgressBar } from "@/components/ui/ProgressBar";
import { Button } from "@/components/ui/button";
import ToggleRow from "@/components/settings/ToggleRow";
import { useNotifications } from "@/context/NotificationContext";
import { useFeatureModules } from "@/context/FeatureModulesContext";
import type { SecuritySettings } from "@/types";

export default function ConfigDeliveryTab() {
  const { success, error: notifyError } = useNotifications();
  const { isEnabled } = useFeatureModules();
  const openvpnEnabled = isEnabled("openvpn");
  const [settings, setSettings] = useState<SecuritySettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    setLoadError(null);
    return getSecuritySettings()
      .then(setSettings)
      .catch((err) => {
        setLoadError(err instanceof ApiError ? err.message : "Ошибка загрузки");
        notifyError(err instanceof ApiError ? err.message : "Ошибка загрузки");
      })
      .finally(() => setLoading(false));
  }, [notifyError]);

  useEffect(() => {
    void load();
  }, [load]);

  const savePublicDownload = async (enabled: boolean) => {
    setSaving(true);
    try {
      const updated = await updateSecuritySettings({
        public_download_enabled: enabled,
      });
      setSettings(updated);
      success("Настройки выдачи профилей сохранены");
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : "Ошибка сохранения");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-4">
      {loading ? (
        <Spinner label="Загрузка настроек выдачи профилей..." className="py-12" />
      ) : loadError ? (
        <div className="space-y-3">
          <SettingsAlert variant="danger" title="Не удалось загрузить настройки выдачи">
            {loadError}
          </SettingsAlert>
          <Button type="button" variant="outline" size="sm" onClick={() => void load()}>
            Повторить
          </Button>
        </div>
      ) : (
        openvpnEnabled &&
        settings && (
          <>
          <InlineProgressBar active={saving} label="Сохранение настроек..." />

          <p className="text-sm text-muted-foreground">
            Готовые файлы маршрутов для Keenetic, MikroTik и TP-Link. Портал и
            ключи продления — в разделе{" "}
            <Link
              to="/users?tab=portal"
              className="font-medium text-foreground underline underline-offset-4 transition-colors hover:text-primary"
            >
              Абоненты → Портал и коды
            </Link>
            .
          </p>

          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="flex items-center gap-2.5">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                  <Router size={16} aria-hidden />
                </span>
                Скачивание маршрутов
              </CardTitle>
              <CardDescription>
                Файлы активного узла — после настройки маршрутизации
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <ToggleRow
                id="public-download"
                label="Ссылка для клиента без входа в панель"
                description="Если выключено — файлы можно скачать только здесь, будучи авторизованным"
                checked={settings.public_download_enabled}
                onCheckedChange={(checked) => void savePublicDownload(checked)}
              />

              {settings.public_download_enabled && (
                <SettingsAlert variant="warning" title="Публичный доступ">
                  Любой с ссылкой сможет скачать маршруты. Не публикуйте ссылку
                  в открытых чатах.
                </SettingsAlert>
              )}

              <RouteResultsPanel
                showPublicLinks={settings.public_download_enabled}
              />
            </CardContent>
          </Card>
          </>
        )
      )}

      <PortalAppLinksCard />
    </div>
  );
}
