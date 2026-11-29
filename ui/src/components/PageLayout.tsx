import {
  AlertTriangle,
  BarChartSquare02,
  CreditCard02,
  DownloadCloud01,
  LogOut01,
  MessageChatCircle,
  Settings01,
  SwitchHorizontal01,
  TrendUp02,
  User01,
  Users01,
} from "@untitledui/icons";
import { type MouseEvent, type ReactNode, useEffect, useState } from "react";
import { Button as AriaButton } from "react-aria-components";
import { useLocation, useNavigate } from "react-router";
import { useAppState } from "@/AppState";
import { clearAuthToken, type UserType } from "@/api/auth";
import { discardRejected } from "@/api/offlineEntries";
import { NavButton } from "@/components/untitled/application/app-navigation/base-components/nav-button";
import type { NavItemType } from "@/components/untitled/application/app-navigation/config";
import { Avatar } from "@/components/untitled/base/avatar/avatar";
import { AvatarLabelGroup } from "@/components/untitled/base/avatar/avatar-label-group";
import { Button } from "@/components/untitled/base/buttons/button";
import { Dropdown } from "@/components/untitled/base/dropdown/dropdown";
import { cx } from "@/utils/cx";
import { logoUrl } from "@/utils/logo";

type PageLayoutProps = {
  title: string;
  description?: string;
  titleTrailing?: ReactNode;
  actions?: ReactNode;
  className?: string;
  children?: ReactNode;
};

export function PageLayout({
  title,
  description,
  titleTrailing,
  actions,
  className,
  children,
}: PageLayoutProps) {
  const { profile, settings, setProfile, setSettings, offline, pending } =
    useAppState();
  const syncStatus = `${offline ? "Offline" : "Online"} · ${pending.length} pending ${pending.length === 1 ? "entry" : "entries"}`;
  const rejected = pending[0]?.rejected ? pending[0] : undefined;
  const location = useLocation();
  const navigate = useNavigate();
  const navigationItems = getNavigationItems(
    profile?.type,
    settings?.aiChatEnabled ?? false,
  );

  function handleNavigate(event: MouseEvent, href?: string) {
    if (!href?.startsWith("/")) {
      return;
    }

    event.preventDefault();
    navigate(href);
  }

  function handleSignOut() {
    clearAuthToken();
    setProfile(undefined);
    setSettings(undefined);
    navigate("/", { replace: true });
  }

  const [installPrompt, setInstallPrompt] =
    useState<BeforeInstallPromptEvent | null>(null);

  useEffect(() => {
    function handleBeforeInstallPrompt(event: Event) {
      event.preventDefault();
      setInstallPrompt(event as BeforeInstallPromptEvent);
    }

    globalThis.addEventListener(
      "beforeinstallprompt",
      handleBeforeInstallPrompt,
    );
    return () => {
      globalThis.removeEventListener(
        "beforeinstallprompt",
        handleBeforeInstallPrompt,
      );
    };
  }, []);

  async function handleInstallApp() {
    if (!installPrompt) return;
    installPrompt.prompt();
    const result = await installPrompt.userChoice;
    if (result.outcome === "accepted") {
      setInstallPrompt(null);
    }
  }

  return (
    <div className="standard-page-shell">
      <header className="standard-page-topbar">
        <div className="standard-page-topbar-inner">
          <a
            href="/"
            className="standard-page-brand"
            aria-label="Go to Renalo home"
            onClick={(event) =>
              handleNavigate(event, defaultRouteFor(profile?.type))
            }
          >
            <img src={logoUrl()} alt="" className="standard-page-logo" />
          </a>

          <nav
            aria-label="Main navigation"
            className="standard-page-topbar-nav"
          >
            <ul>
              {navigationItems.map((item) => (
                <li key={item.label}>
                  <NavButton
                    current={isNavigationItemActive(item, location.pathname)}
                    href={item.href}
                    icon={item.icon}
                    label={item.label}
                    className="standard-page-topbar-nav-link"
                    disableTooltip
                    onClick={(event) => handleNavigate(event, item.href)}
                  >
                    <span className="standard-page-topbar-nav-label">
                      {item.label}
                    </span>
                  </NavButton>
                </li>
              ))}
            </ul>
          </nav>

          <div className="standard-page-topbar-actions">
            {profile ? (
              <Dropdown.Root>
                <AriaButton
                  aria-label="Open account menu"
                  className="standard-page-account-trigger group"
                >
                  <span className="relative inline-flex">
                    <Avatar size="sm" placeholderIcon={User01} rounded />
                    {(offline || pending.length > 0) && (
                      <AlertTriangle
                        aria-label={syncStatus}
                        className="absolute -right-1 -bottom-1 size-4 rounded-full bg-white text-warning-primary"
                      />
                    )}
                  </span>
                  <span className="standard-page-account-labels">
                    <span>{profile.username}</span>
                    <span>{profile.type}</span>
                  </span>
                </AriaButton>
                <Dropdown.Popover
                  placement="bottom right"
                  className="standard-page-account-popover w-60 overflow-hidden rounded-xl"
                >
                  <div className="standard-page-account-menu-header">
                    <AvatarLabelGroup
                      size="lg"
                      title={profile.username}
                      subtitle={profile.type}
                      placeholderIcon={User01}
                      rounded
                    />
                  </div>
                  {(offline || pending.length > 0) && (
                    <div
                      className="border-t border-secondary px-4 py-3 text-sm text-secondary"
                      role="status"
                    >
                      <strong>{syncStatus}</strong>
                      <p>
                        {rejected
                          ? "The server rejected the first change. The queue is paused."
                          : pending.length
                            ? "Changes stay on this device until Renalo syncs them."
                            : "New entries will wait on this device."}
                      </p>
                      {rejected && (
                        <>
                          <p className="break-words">
                            {rejected.method === "POST" ? "New" : "Edited"}{" "}
                            {rejected.path.includes("funds-transfers")
                              ? "transfer"
                              : rejected.path.includes("EXPENSE")
                                ? "expense"
                                : "income"}{" "}
                            · {JSON.parse(rejected.body).date}
                          </p>
                          <Button
                            size="sm"
                            color="secondary"
                            onPress={() => discardRejected(rejected)}
                          >
                            Discard rejected change
                          </Button>
                        </>
                      )}
                    </div>
                  )}
                  <Dropdown.Menu selectionMode="none" aria-label="Account menu">
                    {profile.type === "USER" && (
                      <Dropdown.Item
                        label="Settings"
                        icon={Settings01}
                        selectionIndicator="none"
                        onAction={() => {
                          navigate("/settings");
                        }}
                      />
                    )}
                    <Dropdown.Item
                      label="My Profile"
                      icon={User01}
                      selectionIndicator="none"
                      onAction={() => {
                        navigate("/profile");
                      }}
                    />
                    {installPrompt && (
                      <Dropdown.Item
                        label="Install as desktop app"
                        icon={DownloadCloud01}
                        selectionIndicator="none"
                        onAction={handleInstallApp}
                      />
                    )}
                  </Dropdown.Menu>
                  <Dropdown.Separator />
                  <div className="standard-page-account-menu-footer">
                    <button
                      type="button"
                      className="standard-page-sign-out-button"
                      onClick={handleSignOut}
                    >
                      <LogOut01 aria-hidden="true" />
                      Sign out
                    </button>
                  </div>
                </Dropdown.Popover>
              </Dropdown.Root>
            ) : (
              "Budget workspace"
            )}
          </div>
        </div>
      </header>

      <div className="standard-page-content">
        <div className={cx("standard-page-surface", className)}>
          <header className="standard-page-header">
            <div className="standard-page-heading">
              <div className="standard-page-title-row">
                <h1>{title}</h1>
                {titleTrailing}
              </div>
              {description && (
                <p className="standard-page-description">{description}</p>
              )}
            </div>
            {actions && <div className="standard-page-actions">{actions}</div>}
          </header>

          <main className="standard-page-main">{children}</main>
        </div>
      </div>
    </div>
  );
}

function isNavigationItemActive(item: NavItemType, activeUrl: string) {
  return Boolean(
    item.href &&
      (item.href === activeUrl || activeUrl.startsWith(`${item.href}/`)),
  );
}

function defaultRouteFor(userType?: UserType) {
  return userType === "ADMIN" ? "/user-management" : "/tracking";
}

function getNavigationItems(
  userType: UserType | undefined,
  aiChatEnabled: boolean,
): NavItemType[] {
  if (userType === "ADMIN") {
    return [
      {
        label: "User management",
        href: "/user-management",
        icon: Users01,
      },
    ];
  }

  const items: NavItemType[] = [
    {
      label: "Dashboard",
      href: "/tracking",
      icon: BarChartSquare02,
    },
    {
      label: "Expenses",
      href: "/expenses",
      icon: CreditCard02,
    },
    {
      label: "Incomes",
      href: "/incomes",
      icon: TrendUp02,
    },
    {
      label: "Transfers",
      href: "/transfers",
      icon: SwitchHorizontal01,
    },
  ];

  if (aiChatEnabled) {
    items.push({
      label: "Chat",
      href: "/chat",
      icon: MessageChatCircle,
    });
  }

  return items;
}
