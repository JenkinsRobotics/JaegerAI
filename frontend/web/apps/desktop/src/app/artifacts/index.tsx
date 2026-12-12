import type { ComponentProps } from 'react'

import { LibraryPage } from '../library/library-page'
import type { SetStatusbarItemGroup } from '../shell/statusbar-controls'

interface ArtifactsViewProps extends ComponentProps<'section'> {
  setStatusbarItemGroup?: SetStatusbarItemGroup
}

/** The legacy artifacts URL opens the current Library. */
export function ArtifactsView({ setStatusbarItemGroup: _setStatusbarItemGroup, ...props }: ArtifactsViewProps) {
  return <LibraryPage {...props} />
}
