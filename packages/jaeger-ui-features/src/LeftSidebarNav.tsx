import type { Dispatch, MutableRefObject, RefObject, SetStateAction } from "react";
import { ConversationTimeline, type ConversationTopic } from "./ConversationTimeline";
import { NAV_GROUPS, navIconFor, workspaceNavigation, type WorkspaceView } from "./AppRouter";

type Props = {
  baseUrl: string;
  dest: WorkspaceView;
  leftSidebarOpen: boolean;
  setLeftSidebarOpen: Dispatch<SetStateAction<boolean>>;
  leftSidebarTab: "workspace" | "checkpoints";
  setLeftSidebarTab: Dispatch<SetStateAction<"workspace" | "checkpoints">>;
  topicBusy: boolean;
  loadingOlder: boolean;
  isChatMounted: boolean;
  loadedTopics: ConversationTopic[];
  visibleTopicId?: number;
  composerRef: RefObject<HTMLTextAreaElement | null>;
  setDest: (view: WorkspaceView) => void;
  jumpToLatest: () => void;
  jumpToTopic: (id: number) => void;
  resumeTopic: (topic: ConversationTopic) => void;
  startFreshTopic: () => Promise<void>;
  timelineTargetRef?: MutableRefObject<number | undefined>;
};

export function LeftSidebarNav({
  baseUrl,
  dest,
  leftSidebarOpen,
  setLeftSidebarOpen,
  leftSidebarTab,
  setLeftSidebarTab,
  topicBusy,
  loadingOlder,
  isChatMounted,
  loadedTopics,
  visibleTopicId,
  composerRef,
  setDest,
  jumpToLatest,
  jumpToTopic,
  resumeTopic,
  startFreshTopic,
}: Props) {
  return (
    <aside id="jg-left-sidebar" className="jg-ushell__sidebar" aria-label="Primary navigation" hidden={!leftSidebarOpen}>
      <div className="jg-ushell__sidebar-top">
        <button
          type="button"
          className="jg-ushell__drawer-close"
          aria-label="Close left sidebar"
          onClick={() => {
            setLeftSidebarOpen(false);
            document.querySelector<HTMLButtonElement>('[aria-controls="jg-left-sidebar"]')?.focus();
          }}
        >
          ×
        </button>
        <button
          type="button"
          className="jg-ushell__new-btn"
          disabled={topicBusy}
          title="Start a fresh topic context in this continuous thread (preserves full timeline and memory)"
          onClick={() => {
            setDest("chat");
            jumpToLatest();
            composerRef.current?.focus();
            void startFreshTopic();
          }}
        >
          <span aria-hidden="true">+</span>
          <span>{topicBusy ? "Starting…" : "New Topic"}</span>
        </button>
        <div className="jg-tabs-inline" role="tablist" aria-label="Left sidebar mode">
          <button
            type="button"
            role="tab"
            aria-selected={leftSidebarTab === "workspace"}
            data-active={leftSidebarTab === "workspace"}
            onClick={() => setLeftSidebarTab("workspace")}
          >
            Workspace
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={leftSidebarTab === "checkpoints"}
            data-active={leftSidebarTab === "checkpoints"}
            onClick={() => setLeftSidebarTab("checkpoints")}
          >
            Checkpoints
          </button>
        </div>
      </div>

      {leftSidebarTab === "workspace" ? (
        <nav className="jg-ushell__rail" aria-label="Destinations">
          {NAV_GROUPS.map((group) => (
            <div key={group} className="jg-ushell__rail-group">
              <div className="jg-ushell__rail-heading">{group}</div>
              {workspaceNavigation
                .filter((item) => item.id !== "settings" && item.group === group)
                .map((item) => (
                  <a
                    key={item.id}
                    className="jg-ushell__rail-btn"
                    href={item.path}
                    aria-current={dest === item.id ? "page" : undefined}
                    onClick={(e) => {
                      if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
                      e.preventDefault();
                      setDest(item.id);
                    }}
                  >
                    <span className="jg-ushell__rail-icon">{navIconFor(item.id)}</span>
                    <span>{item.label}</span>
                  </a>
                ))}
            </div>
          ))}
        </nav>
      ) : (
        <div className="jg-ushell__sidebar-tracker">
          <ConversationTimeline
            mode="panel"
            baseUrl={baseUrl}
            open={leftSidebarOpen && leftSidebarTab === "checkpoints"}
            loadedTopics={loadedTopics}
            visibleTopicId={visibleTopicId}
            busy={loadingOlder}
            onJump={(id) => {
              if (!isChatMounted) setDest("chat");
              jumpToTopic(id);
            }}
            onResume={(topic) => {
              if (!isChatMounted) setDest("chat");
              resumeTopic(topic);
            }}
            onLatest={() => {
              if (!isChatMounted) setDest("chat");
              jumpToLatest();
            }}
          />
        </div>
      )}

      <div className="jg-ushell__sidebar-footer">
        <a
          className="jg-ushell__rail-btn jg-ushell__settings-link"
          href="/settings"
          aria-current={dest === "settings" ? "page" : undefined}
          onClick={(e) => {
            if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
            e.preventDefault();
            setDest("settings");
          }}
        >
          <span>Settings</span>
        </a>
      </div>
    </aside>
  );
}
