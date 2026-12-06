/** Shared linear engineering-mileage projection; callers choose their own scale and viewport. */
export function engineeringX(mileageM: number, originMileageM: number, pixelsPerMeter: number, insetPx: number): number {
  return insetPx + (mileageM - originMileageM) * pixelsPerMeter
}
