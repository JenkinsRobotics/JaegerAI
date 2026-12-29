// Responsive device region classifier for planned iPhone, iPad (portrait/landscape/split), and Mac regions.
// Aligned with sizeClass.ts breakpoints so CSS and JS share one source of truth.

import { isShortHeightViewport, resolveSizeClass, type ViewportSizeClass } from './sizeClass.ts';

export type DeviceRegion = 'iphone' | 'ipad-portrait' | 'ipad-landscape' | 'mac';

export interface ResponsiveRegionSpec {
  region: DeviceRegion;
  sizeClass: ViewportSizeClass;
  shortHeight: boolean;
  hasBottomBar: boolean;
  hasSidebar: boolean;
  columns: 1 | 2 | 3;
}

export function resolveDeviceRegion(width: number, height: number): DeviceRegion {
  const sc = resolveSizeClass(width);
  if (sc === 'compact' || isShortHeightViewport(width, height)) return 'iphone';
  if (sc === 'medium') return 'ipad-portrait';
  if (sc === 'regular') return 'ipad-landscape';
  return 'mac';
}

export function describeResponsiveRegion(width: number, height: number): ResponsiveRegionSpec {
  const sizeClass = resolveSizeClass(width);
  const shortHeight = isShortHeightViewport(width, height);
  const region = resolveDeviceRegion(width, height);
  if (region === 'iphone') {
    return { region, sizeClass, shortHeight, hasBottomBar: true, hasSidebar: false, columns: 1 };
  }
  if (region === 'ipad-portrait') {
    return { region, sizeClass, shortHeight, hasBottomBar: false, hasSidebar: true, columns: 2 };
  }
  if (region === 'ipad-landscape') {
    return { region, sizeClass, shortHeight, hasBottomBar: false, hasSidebar: true, columns: 2 };
  }
  return { region, sizeClass, shortHeight, hasBottomBar: false, hasSidebar: true, columns: 3 };
}
