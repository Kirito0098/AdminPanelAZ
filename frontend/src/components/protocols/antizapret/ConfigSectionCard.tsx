import type { ReactNode } from "react";
import type { LucideIcon } from "lucide-react";
import type { AntizapretSettingField } from "@/types";
import type { GroupedSection } from "./antizapretConfigSchema";
import { isFlagOn } from "./antizapretConfigSchema";
import { useState } from "react";
import { Link } from "react-router-dom";
import {
  ChevronDown,
  Globe,
  Headphones,
  Cloud,
  Send,
  Phone,
  Gamepad2,
  ArrowUpRight,
  ShieldCheck,
  Waypoints,
  SlidersHorizontal,
} from "lucide-react";
import { Switch } from "@/components/ui/switch";
import ConfigFieldRow from "./ConfigFieldRow";
import { sectionEnabledCount } from "./antizapretConfigSchema";

type ConfigSectionCardProps = {
  showWarper?: boolean;
  showRouting?: boolean;
  section: GroupedSection;
  draft: Record<string, string>;
  dirtySet: Set<string>;
  disabled: boolean;
  onDraftChange: (key: string, value: string) => void;
};

const icons: Partial<Record<string, LucideIcon>> = {
  route_all: Globe,
  discord_include: Headphones,
  cloudflare_include: Cloud,
  telegram_include: Send,
  whatsapp_include: Phone,
  roblox_include: Gamepad2,
};
const hints: Record<string, string> = {
  route_all: "Кроме .ru, .рф и адресов из exclude-hosts.txt",
  discord_include: "IP-адреса голосовых серверов",
  cloudflare_include: "Сайты и сервисы за Cloudflare",
  telegram_include: "Сообщения, каналы и группы",
  whatsapp_include: "Звонки, переписка и медиа",
  roblox_include: "Игры, платежи и общение",
  ssh_protection: "Ограничить попытки входа с одного IP",
  attack_protection: "Блокировать подозрительные подключения",
  scan_protection: "Не отвечать на ping и запросы к закрытым портам",
  flood_protection: "Ограничить число соединений от одного клиента",
  torrent_guard: "При обнаружении торрентов отключать VPN на минуту",
  restrict_forward: "Блокировать запросы к адресам вне списков маршрутизации",
  client_isolation: "Ограничить доступ клиентов к серверу, кроме DNS",
  ANTIZAPRET_ADBLOCK: "Для профилей antizapret-*",
  VPN_ADBLOCK: "Для профилей vpn-*",
  clear_hosts: "Удалять совпадения и из вашего списка include-hosts.txt",
  clear_dns_cache: "После обновления списков и по расписанию",
  OPENVPN_BACKUP_TCP: "80, 443, 504, 508",
  OPENVPN_BACKUP_UDP: "80, 443, 504, 508",
  WIREGUARD_BACKUP: "540, 580",
  alternative_client_ip: "172.29.8.x и 172.28.8.x вместо сетей 10.x",
  alternative_fake_ip: "198.18.0.0/15 вместо 10.30.0.0/15",
  WARP_PROTECTION: "Остановить трафик при потере связи с WARP",
  DNS_WARP: "Отправлять DNS-запросы через туннель",
  reconnect_warp: "Каждую ночь и при обновлении списков",
};
const headings: Record<string, string[]> = {
  "Маршрутизация трафика": ["Сервисы", "Что направлять через AntiZapret"],
  "Безопасность сервера": ["Защита сервера", "Сохранение перезапустит службу AntiZapret"],
  AdBlock: ["Блокировка рекламы", "Реклама, трекеры и фишинг"],
  "Очистка списков": ["Очистка списков", "При автоматическом обновлении"],
  "Резервные порты": ["Резервные порты", "Если основной порт недоступен"],
  "Подсети клиентов": [
    "Подсети клиентов",
    "Смена затронет всех клиентов. Пересоберите профили и переподключите клиентов.",
  ],
};
function Row({
  f,
  value,
  dirty,
  disabled,
  change,
  provider,
}: {
  f: AntizapretSettingField;
  value: string;
  dirty: boolean;
  disabled: boolean;
  change: (value: string) => void;
  provider: boolean;
}) {
  const [open, setOpen] = useState(false);
  const Icon = icons[f.key];
  const hint = hints[f.key] || (f.description ?? "").replace("Список ", "");
  const code = f.param_label || f.env || f.key;
  if (f.type !== "flag")
    return (
      <div className="az-input">
        <ConfigFieldRow
          field={{ ...f, description: "" }}
          value={value}
          dirty={dirty}
          disabled={disabled}
          onChange={change}
        />
        <details>
          <summary>
            {(
              {
                ANTIZAPRET_WARP: "Домены и исключения",
                VPN_WARP: "Как работает полный VPN",
                warp_endpoint: "Адрес и порт сервера",
                WARP_MTU: "Размер пакета",
              } as Record<string, string>
            )[f.key] || code}
          </summary>
          <div className="az-explain">
            <code>{code}</code>
            <p>{f.description}</p>
          </div>
        </details>
      </div>
    );
  return (
    <div className="az-line" data-changed={dirty}>
      <button
        className="az-fold"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        type="button"
      >
        {(provider || Icon) && (
          <span className="az-mark" data-key={f.key}>
            {Icon ? <Icon size={17} /> : f.title.slice(0, 2).toUpperCase()}
          </span>
        )}
        <span>
          <strong>
            {f.title}
            <ChevronDown size={13} />
          </strong>
          <small>{hint}</small>
        </span>
      </button>
      <Switch
        id={f.html_id || f.key}
        aria-label={f.title}
        disabled={disabled}
        checked={isFlagOn(value)}
        onCheckedChange={(v) => change(v ? "y" : "n")}
      />
      {open && (
        <div className="az-explain">
          <code>{code}</code>
          <p>{f.description}</p>
          {f.key === "discord_include" && (
            <a
              href="https://github.com/GubernievS/AntiZapret-VPN/commits/main/setup/root/antizapret/download/discord-ips.txt"
              target="_blank"
              rel="noopener noreferrer"
            >
              История списка на GitHub <ArrowUpRight size={13} />
            </a>
          )}
        </div>
      )}
    </div>
  );
}
export default function ConfigSectionCard({
  section,
  draft,
  dirtySet,
  disabled,
  onDraftChange,
  showRouting,
  showWarper,
}: ConfigSectionCardProps) {
  const provider = section.title === "Хостинги и CDN";
  const block = (
    fields: AntizapretSettingField[],
    title: string,
    subtitle: string | undefined,
    Icon: LucideIcon,
    link: ReactNode = null,
  ) => {
    if (!fields.length) return null;
    const { enabled, total } = sectionEnabledCount(fields, draft);
    return (
      <section className="az-panel" data-legacy={provider || undefined}>
        <header>
          <div>
            <h2>
              <Icon size={17} />
              {title}
            </h2>
            <p>
              {subtitle} {link}
            </p>
          </div>
          {total > 0 && (
            <span className="az-count" title="Включено">
              <b>{enabled}</b> / {total}
            </span>
          )}
        </header>
        {fields.map((f) => (
          <Row
            key={f.key}
            f={f}
            value={draft[f.key] ?? ""}
            dirty={dirtySet.has(f.key)}
            disabled={disabled}
            provider={provider}
            change={(v) => onDraftChange(f.key, v)}
          />
        ))}
      </section>
    );
  };
  if (section.title === "Cloudflare WARP") {
    const modes = section.fields.filter((f) => f.type === "choice");
    const flags = section.fields.filter((f) => f.type === "flag");
    const inputs = section.fields.filter((f) => !["choice", "flag"].includes(f.type));
    return (
      <div className="az-warp-grid">
        {block(
          modes,
          "Режимы WARP",
          "Встроенный WARP AntiZapret.",
          Waypoints,
          showWarper && (
            <Link to="/protocols/warper">
              Отдельный AZ-WARP <ArrowUpRight size={13} />
            </Link>
          ),
        )}
        {block(flags, "Защита и DNS", "При работе через WARP", ShieldCheck)}
        {block(
          inputs,
          "Параметры туннеля",
          "Оставьте поля пустыми для стандартных значений",
          SlidersHorizontal,
        )}
      </div>
    );
  }
  const [name, subtitle] = headings[section.title] || [section.title, section.description];
  return block(
    section.fields,
    name,
    subtitle,
    section.icon,
    provider && showRouting ? (
      <Link to="/routing?tab=providers">
        Настроить списки панели в «Маршрутизации» <ArrowUpRight size={13} />
      </Link>
    ) : null,
  );
}
