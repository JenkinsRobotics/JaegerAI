import type { ReactNode } from "react";
import { DroidPage } from "./DroidPage";
import { HermesChatView } from "./hermes-chat/HermesChatView";
import { operatorPage } from "./operator-pages";
import { Panes } from "./Panes";
import { ProductPage } from "./product/ProductPage";
import { enginePages, productTitles } from "./product/registry";
import { Editors } from "./robot/pages/editors/Editors";
import { PAGES } from "./robot/pages/registry";
import { Scheduled } from "./Scheduled";
import { isSettingsRoute, settingsTarget } from "./settings/catalog";
import { settingsRoute } from "./settings/SettingsRoutes";
import { SettingsSurface } from "./settings/SettingsSurface";
import { StudioChatView } from "./StudioChatView";
import { LivePagesView } from "./team/LivePagesView";
import { RoomsView } from "./team/RoomsView";
import { RoutinesAcpView } from "./team/RoutinesAcpView";
import type { StudioSessionController } from "./useStudioSession";
import { Efficiency } from "./work/Efficiency";
import { WorkCenter } from "./work/WorkCenter";
import { Workspace } from "./Workspace";

export function StudioRouteSwitch({
  compact,
  session,
}: {
  compact: boolean;
  session: StudioSessionController;
}) {
  const { route, page, setPage, state, settings, setSettings, act, refresh, setError, navigateProduct } = session;
  let content: ReactNode = null;

  if (page === "chat") {
    content = <StudioChatView compact={compact} session={session} />;
  }
  if (page === "chat-v2") {
    content = <HermesChatView />;
  }
  if (page === "rooms") content = <RoomsView />;
  if (page === "pages") {
    content = (
      <LivePagesView
        onAskBot={(prompt) => {
          session.setDraft(prompt);
          location.hash = "chat";
          setPage("chat");
        }}
      />
    );
  }
  if (page === "routines") content = <RoutinesAcpView onOpenBot={session.openBotDm} />;
  if (page === "workspace" || page === "tasks" || page === "goals") {
    content = (
      <Panes id="workspace" panes={[{
        id: "workspace",
        title: "Workspace",
        content: <Workspace
          tick={`${state.status}${state.queued}`}
          view={page === "workspace" ? "files" : page}
          onViewChange={view => {
            const target = view === "files" ? "workspace" : view;
            location.hash = isSettingsRoute(route) ? settingsTarget(target) : target;
          }}
        />,
      }]} />
    );
  }
  if (page === "efficiency") content = <Efficiency />;
  if (page === "board" || page === "subagents" || page === "cadence" || page === "proposals") {
    content = <WorkCenter view={page} tick={`${state.status}${state.queued}`} />;
  }
  if (settings) {
    content = operatorPage(page, { settings, setSettings, state, act, refresh, setError }) || content;
  }
  const extra = PAGES.find(p => p.id === page);
  if (extra) {
    content = (
      <div className="robot-ui">
        <extra.Page
          go={id => {
            const raw = id === "home" ? "chat" : id;
            const target = isSettingsRoute(route) ? settingsTarget(raw) : raw;
            location.hash = target;
            setPage(target);
          }}
        />
      </div>
    );
  }
  if (page === "droid") content = <DroidPage onNavigate={target => { location.hash = target; setPage(target); }} />;
  if (page === "scheduled") content = <Scheduled />;
  if (["scenes", "sequences", "bitmaps"].includes(page)) {
    content = (
      <div className="robot-ui">
        <Editors
          key={page}
          initialKind={page === "scenes" ? "scene" : page === "bitmaps" ? "bitmap" : "mscript"}
          go={id => { location.hash = id === "home" ? "perform" : id; }}
        />
      </div>
    );
  }
  content = settingsRoute(page) || content;
  if (isSettingsRoute(route)) content = <SettingsSurface>{content}</SettingsSurface>;
  if (page in enginePages) content = <ProductPage page={enginePages[page]} theme={settings?.app?.theme} onNavigate={navigateProduct} />;
  if (page in productTitles) content = <ProductPage page={page} theme={settings?.app?.theme} onNavigate={navigateProduct} />;

  return <>{content}</>;
}
