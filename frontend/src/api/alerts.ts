// The email alert endpoints (docs/alerts.md, section 2), through the typed client like
// every other endpoint, so errors are the usual ApiError.

import { apiClient, unwrap } from "./client";
import type {
  AlertConfirmResult,
  AlertSubscribeAccepted,
  AlertSubscribeRequest,
  AlertUnsubscribeResult,
} from "./models";

/** Start a double opt-in sign-up. Every valid request gets the same 202, by design. */
export function subscribeToAlerts(
  request: AlertSubscribeRequest,
  signal?: AbortSignal,
): Promise<AlertSubscribeAccepted> {
  return unwrap(apiClient.POST("/api/v1/alerts/subscriptions", { body: request, signal }));
}

/** Confirm a sign-up with the token from the confirmation email. */
export function confirmAlerts(token: string, signal?: AbortSignal): Promise<AlertConfirmResult> {
  return unwrap(apiClient.POST("/api/v1/alerts/confirm", { body: { token }, signal }));
}

/** Unsubscribe (and delete the subscription) with the token from an alert email. */
export function unsubscribeFromAlerts(token: string, signal?: AbortSignal): Promise<AlertUnsubscribeResult> {
  return unwrap(apiClient.POST("/api/v1/alerts/unsubscribe", { body: { token }, signal }));
}
