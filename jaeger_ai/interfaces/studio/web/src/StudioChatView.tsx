import { Activity } from "./Activity";
import { Avatar } from "./Avatar";
import { ErrorBoundary } from "./ErrorBoundary";
import { Panes } from "./Panes";
import { StudioChatPane } from "./StudioChatPane";
import type { StudioSessionController } from "./useStudioSession";
import { Workspace } from "./Workspace";

export function StudioChatView({
  compact,
  session,
}: {
  compact: boolean;
  session: StudioSessionController;
}) {
  return (
    <Panes
      id={compact ? "chat-window" : "chat"}
      panes={[
        {
          id: "chat",
          title: "Conversation",
          content: (
            <ErrorBoundary label="Conversation">
              <StudioChatPane
                compact={compact}
                currentSession={session.currentSession}
                showingMainPreview={session.showingMainPreview}
                mainPreview={session.mainPreview}
                setMainPreview={session.setMainPreview}
                allClosed={session.allClosed}
                tabs={session.tabs}
                conversations={session.conversations}
                chatBusy={session.chatBusy}
                streamingSessions={session.streamingSessions}
                openMainChat={session.openMainChat}
                changeChat={session.changeChat}
                closeTab={session.closeTab}
                selectedBot={session.selectedBot}
                state={session.state}
                settings={session.settings}
                act={session.act}
                history={session.history}
                activeTurn={session.activeTurn}
                feed={session.feed}
                feedByRequest={session.feedByRequest}
                foldTurnId={session.foldTurnId}
                earlierShown={session.earlierShown}
                checkpoints={session.checkpoints}
                pinnedIds={session.pinnedIds}
                handleEditTurn={session.handleEditTurn}
                handleTogglePin={session.handleTogglePin}
                handleReadTurn={session.handleReadTurn}
                handleShowActivityDetails={session.handleShowActivityDetails}
                stick={session.stick}
                commands={session.commands}
                updateQueue={session.updateQueue}
                draft={session.draft}
                setDraft={session.setDraft}
                editing={session.editing}
                setEditing={session.setEditing}
                images={session.images}
                changeImages={session.changeImages}
                attachments={session.attachments}
                changeAttachments={session.changeAttachments}
                suggestion={session.suggestion}
                predictions={session.predictions}
                setPredictions={session.setPredictions}
                chatMenu={session.chatMenu}
                setChatMenu={session.setChatMenu}
                sending={session.sending}
                send={session.send}
                setSettings={session.setSettings}
                setState={session.setState}
                openMain={session.openMain}
                setPage={session.setPage}
                setError={session.setError}
              />
            </ErrorBoundary>
          ),
        },
        ...(session.avatarShown && session.settings ? [{
          id: "avatar",
          title: "Avatar",
          content: (
            <ErrorBoundary label="Avatar">
              <Avatar
                settings={session.settings.avatar}
                onSettings={(avatar) => session.settings && session.setSettings({ ...session.settings, avatar })}
                onClose={session.toggleAvatar}
              />
            </ErrorBoundary>
          ),
        }] : []),
        ...(!compact && session.workspaceVisible ? [{
          id: "workspace",
          title: "Workspace",
          content: (
            <ErrorBoundary label="Workspace">
              <Workspace tick={`${session.state.status}${session.state.queued}`} />
            </ErrorBoundary>
          ),
        }] : []),
        ...(session.activityVisible ? [{
          id: "activity",
          title: "Activity",
          content: (
            <ErrorBoundary label="Activity">
              <Activity events={session.feed} />
            </ErrorBoundary>
          ),
        }] : []),
      ]}
    />
  );
}
