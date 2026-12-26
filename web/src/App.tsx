import { useEffect, useRef } from "react";
import {
  MutationCache,
  QueryCache,
  QueryClient,
  QueryClientProvider,
  useQueryClient,
} from "@tanstack/react-query";
import { api, ApiError } from "./lib/api";
import { describeAuthError, isAuthError, probeAccess, reportAuthError, useAuthGate } from "./lib/access";
import type { AuthErrorInfo } from "./lib/access";
import { installNativeDrop } from "./lib/nativeDrop";
import { useBootstrap } from "./lib/queries";
import type { AppUpdateEnvelope } from "./lib/types";
import { NUMBERED_PAGES, NUMBERED_PAGE_MAX, lastPageHash, rememberLastPage, useRoute, settingsHash } from "./lib/router";
import { applyTheme, normalizeTheme } from "./lib/theme";
import { useServerEvents } from "./lib/useEvents";
import { useUiStore } from "./stores/ui";
import { toast } from "./stores/toasts";
import { AppShell } from "./components/AppShell";
import { AppUpdateDialog } from "./components/AppUpdateDialog";
import { Onboarding } from "./components/Onboarding";
import { Toaster } from "./components/Toaster";
import { Logo } from "./components/Logo";
import { Button, Card, CardBody, PageMetaProvider, Spinner, TooltipProvider } from "./components/ui";
import { OverviewPage } from "./pages/Overview";
import { GeneratePage } from "./pages/Generate";
import { MinimalPage } from "./pages/Minimal";
import { MvPage } from "./pages/Mv";
import { QueuePage } from "./pages/Queue";
import { SettingsPage } from "./pages/Settings";
import { ServePage } from "./pages/Serve";
import { LibraryPage } from "./pages/Library";
import { AssetsPage } from "./pages/Assets";
import { PresetsPage } from "./pages/Presets";
import { ToolsPage } from "./pages/Tools";
import { RefModPage } from "./pages/RefMod";
import { DubPage } from "./pages/Dub";
import { InpaintPage } from "./pages/Inpaint";
import { StoryboardHomePage } from "./pages/StoryboardHome";
import { StoryboardRecentPage } from "./pages/StoryboardRecent";
import { StoryboardPage } from "./pages/Storyboard";
import { PromptAssistantPage } from "./pages/PromptAssistant";
import { AudioAsrPage } from "./pages/AudioAsr";
import { AudioClonePage } from "./pages/AudioClone";
import { TutorialsPage } from "./pages/Tutorials";

export default function App() {
  const bootstrapQuery = useBootstrap();
  const queryClient = useQueryClient();
  const reduceMotion = useUiStore((state) => state.reduceMotion);
  const wizardDismissed = useUiStore((state) => state.wizardDismissed);
  const dismissWizard = useUiStore((state) => state.dismissWizard);
  const theme = useUiStore((state) => state.theme);
  const setTheme = useUiStore((state) => state.setTheme);
  const { route, navigate } = useRoute();
  const authError = useAuthGate((state) => state.error);
  useServerEvents();

  useEffect(() => {
    installNativeDrop();
  }, []);

  // The server's ui.theme is canonical. The local cache only prevents a
  // first-paint flash; once bootstrap arrives, reconcile the two.
  const serverTheme = bootstrapQuery.data
    ? normalizeTheme(bootstrapQuery.data.settings.settings.ui.theme)
    : null;
  useEffect(() => {
    if (serverTheme && useUiStore.getState().theme !== serverTheme) setTheme(serverTheme);
  }, [serverTheme, setTheme]);

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  // "上次打开的页面" is only restored once per launch, and only when the window
  // opened without an explicit hash. The hash is recorded on navigation, so the
  // initial blank load cannot overwrite the remembered page.
  const restoreHandled = useRef(false);
  const startPage = bootstrapQuery.data?.settings.settings.ui.startPage ?? "overview";
  useEffect(() => {
    if (!bootstrapQuery.data || restoreHandled.current) return;
    restoreHandled.current = true;
    if (startPage !== "last") return;
    const current = window.location.hash;
    if (current && current !== "#" && current !== "#/") return;
    const target = lastPageHash();
    if (target) navigate(target);
  }, [bootstrapQuery.data, startPage, navigate]);

  useEffect(() => {
    const onHashChange = () => rememberLastPage(window.location.hash);
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  useEffect(() => {
    document.documentElement.dataset.reduceMotion = reduceMotion ? "true" : "false";
  }, [reduceMotion]);

  // Check for a newer engine once per launch (the backend caches the answer).
  const checkOnStart = bootstrapQuery.data?.settings.settings.ui.checkOnStart !== false;
  const engineReady = Boolean(bootstrapQuery.data?.engine?.active);
  useEffect(() => {
    if (!bootstrapQuery.data || !checkOnStart || !engineReady) return;
    let cancelled = false;
    api
      .checkUpdate(false)
      .then((result) => {
        if (cancelled || !result.check.updateAvailable) return;
        toast.info(`发现新引擎 ${result.check.latest}`, "可在「设置 → 引擎」更新");
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [bootstrapQuery.data, checkOnStart, engineReady]);

  // Check for a newer desktop client once per launch. Independent from the
  // engine check: the two release trains move separately.
  const checkAppOnStart = bootstrapQuery.data?.settings.settings.ui.checkAppUpdate !== false;
  const appUpdateChecked = useRef(false);
  useEffect(() => {
    if (!bootstrapQuery.data || !checkAppOnStart || appUpdateChecked.current) return;
    appUpdateChecked.current = true;
    let cancelled = false;
    api
      .checkAppUpdate(false)
      .then((result) => {
        if (cancelled) return;
        const check = result.check;
        if (!check) return;
        queryClient.setQueryData<AppUpdateEnvelope>(["app-update"], (current) =>
          current ? { ...current, check } : current,
        );
        // Also refetch the full envelope so an in-flight GET that started
        // before this check cannot leave the top-bar pill without a value.
        void queryClient.invalidateQueries({ queryKey: ["app-update"] });
        if (check.updateAvailable) {
          toast.info(
            `发现新版本 ${check.latest}`,
            "点击顶栏「客户端可更新」查看更新说明并一键安装",
          );
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [bootstrapQuery.data, checkAppOnStart, queryClient]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key === ",") {
        event.preventDefault();
        navigate(settingsHash("general"));
        return;
      }
      // Ctrl+1 … Ctrl+8 jump between the numbered pages. Digits never collide
      // with typing in a field, so this does not need a focus guard. The upper
      // bound follows NUMBERED_PAGES so adding a page only touches router.ts.
      if (
        (event.ctrlKey || event.metaKey) &&
        !event.altKey &&
        !event.shiftKey &&
        new RegExp(`^[1-${NUMBERED_PAGE_MAX}]$`).test(event.key)
      ) {
        const page = NUMBERED_PAGES[Number(event.key) - 1];
        if (!page) return;
        event.preventDefault();
        navigate(page.hash);
        return;
      }
      // F5 refreshes cached server state instead of reloading the WebView. The
      // browser default would drop the SPA back to the boot screen and lose the
      // unsaved workbench draft, so it is always intercepted.
      if (event.key === "F5" && !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey) {
        event.preventDefault();
        void queryClient.invalidateQueries();
        toast.info("已刷新当前数据", "重新从本地服务读取");
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [navigate, queryClient]);

  if (authError) {
    return <AuthGateScreen error={authError} />;
  }

  if (bootstrapQuery.isLoading) {
    return (
      <div className="boot-screen">
        <div className="boot-logo">
          <Logo size={56} />
        </div>
        <h1>Tela Desktop</h1>
        <div className="boot-status">
          <Spinner size={16} />
          正在连接本地服务…
        </div>
        <p className="muted small">首次启动会读取硬件与引擎状态。</p>
      </div>
    );
  }

  if (bootstrapQuery.isError || !bootstrapQuery.data) {
    const error = bootstrapQuery.error;
    const message = error instanceof ApiError ? error.message : error instanceof Error ? error.message : "无法连接到本地服务";
    const detail = error instanceof ApiError ? error.detail : "";
    return (
      <div className="boot-screen">
        <Card className="boot-error">
          <CardBody>
            <h1>加载失败</h1>
            <p className="muted">本地 API 未响应。请检查应用日志后重试。</p>
            <pre className="boot-error-detail">{message}{detail ? `\n${detail}` : ""}</pre>
            <div className="row gap-2">
              <Button variant="primary" onClick={() => void bootstrapQuery.refetch()}>
                重试
              </Button>
              <Button variant="ghost" onClick={() => window.location.reload()}>
                重新加载界面
              </Button>
            </div>
          </CardBody>
        </Card>
      </div>
    );
  }

  const bootstrap = bootstrapQuery.data;

  const page = (() => {
    switch (route.name) {
      case "generate":
        return <GeneratePage bootstrap={bootstrap} onNavigate={navigate} />;
      case "minimal":
        return <MinimalPage bootstrap={bootstrap} onNavigate={navigate} />;
      case "audio-asr":
        return <AudioAsrPage onNavigate={navigate} />;
      case "audio-clone":
        return <AudioClonePage onNavigate={navigate} />;
      case "mv":
        return <MvPage key={route.projectId} projectId={route.projectId} onNavigate={navigate} />;
      case "queue":
        return <QueuePage key={route.jobId} initialJobId={route.jobId} />;
      case "library":
        return <LibraryPage key={route.itemId} initialItemId={route.itemId} onNavigate={navigate} />;
      case "assets":
        // `#/assets/downloads` is the same page with the download centre open.
        return (
          <AssetsPage
            key={route.key}
            bootstrap={bootstrap}
            onNavigate={navigate}
            initialDownloads={route.key === "downloads"}
          />
        );
      case "presets":
        return <PresetsPage onNavigate={navigate} />;
      case "settings":
        return <SettingsPage tab={route.tab} bootstrap={bootstrap} onNavigate={navigate} />;
      case "tools":
        return <ToolsPage onNavigate={navigate} />;
      case "refmod":
        return <RefModPage onNavigate={navigate} />;
      case "dub":
        return <DubPage onNavigate={navigate} />;
      case "inpaint":
        return <InpaintPage onNavigate={navigate} />;
      case "storyboard-home":
        return <StoryboardHomePage onNavigate={navigate} />;
      case "storyboard-recent":
        return <StoryboardRecentPage onNavigate={navigate} />;
      case "storyboard":
        return <StoryboardPage key={route.id} initialId={route.id} onNavigate={navigate} />;
      case "prompt-assistant":
        return <PromptAssistantPage onNavigate={navigate} />;
      case "serve":
        return <ServePage onNavigate={navigate} />;
      case "tutorials":
        return <TutorialsPage />;
      case "overview":
        return <OverviewPage bootstrap={bootstrap} onNavigate={navigate} />;
      default:
        return (
          <div className="page">
            <Card>
              <CardBody>
                <h2>页面不存在</h2>
                <p className="muted">未知路由：{route.name === "notfound" ? route.hash : ""}</p>
                <Button onClick={() => navigate("#/")}>返回总览</Button>
              </CardBody>
            </Card>
          </div>
        );
    }
  })();

  return (
    <TooltipProvider>
      <PageMetaProvider>
        <AppShell bootstrap={bootstrap} route={route} onNavigate={navigate}>
          {page}
        </AppShell>
        <Onboarding open={bootstrap.firstRun && !wizardDismissed} bootstrap={bootstrap} onClose={dismissWizard} onNavigate={navigate} />
        <AppUpdateDialog />
        <Toaster />
      </PageMetaProvider>
    </TooltipProvider>
  );
}

const queryClient = new QueryClient({
  // Auth rejections are not a toast: 401/403 replace the page with an
  // actionable screen (429 is a warning toast and the page stays). Retrying
  // them would only delay that verdict and send the same doomed request twice.
  queryCache: new QueryCache({ onError: (error) => reportAuthError(error) }),
  mutationCache: new MutationCache({ onError: (error) => reportAuthError(error) }),
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      retry: (failureCount, error) => !isAuthError(error) && failureCount < 1,
      refetchOnWindowFocus: false,
    },
  },
});

export function Root() {
  return (
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  );
}

/**
 * Full-page stand-in for a rejected credential (`ACCESS_DENIED` /
 * `AUTH_REQUIRED`). It replaces the app instead of raising a toast, because
 * the reason ("your session died", "the LAN secret is missing") is the one
 * thing the user has to act on.
 *
 * Rate limiting (`ACCESS_LOCKED`) never reaches this screen: it is temporary
 * and per-source, so it stays a warning toast and the page keeps working.
 */
function AuthGateScreen({ error }: { error: AuthErrorInfo }) {
  const queryClient = useQueryClient();
  const { title, hint } = describeAuthError(error.code);
  const detail = [
    `错误码：${error.code}${error.status ? `（HTTP ${error.status}）` : ""}`,
    error.message,
    error.detail,
  ]
    .filter(Boolean)
    .join("\n");

  // The credential is usually repaired elsewhere (another tab opening ?k=, a
  // restarted service). Probe the API until it accepts us again, then drop the
  // gate on our own instead of making the user guess when to retry.
  useEffect(() => {
    let cancelled = false;
    const check = async () => {
      if (await probeAccess()) {
        if (cancelled) return;
        useAuthGate.getState().clear();
        await queryClient.invalidateQueries();
      }
    };
    const timer = window.setInterval(() => {
      void check();
    }, 4_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [queryClient]);

  const retry = () => {
    useAuthGate.getState().clear();
    void queryClient.invalidateQueries();
  };

  return (
    <div className="boot-screen">
      <Card className="boot-error">
        <CardBody>
          <h1>{title}</h1>
          <p className="muted">{hint}</p>
          <p className="muted small">凭据恢复后会自动重试，无需手动刷新。</p>
          <pre className="boot-error-detail">{detail}</pre>
          <div className="row gap-2">
            <Button variant="primary" onClick={retry}>
              重试
            </Button>
            <Button variant="ghost" onClick={() => window.location.reload()}>
              重新载入界面
            </Button>
          </div>
        </CardBody>
      </Card>
    </div>
  );
}
