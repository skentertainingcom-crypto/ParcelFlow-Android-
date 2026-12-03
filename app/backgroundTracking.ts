import AsyncStorage from '@react-native-async-storage/async-storage';
import * as SecureStore from 'expo-secure-store';
import * as Notifications from 'expo-notifications';
import * as TaskManager from 'expo-task-manager';
import * as BackgroundTask from 'expo-background-task';

const TASK_NAME = 'PARCELFLOW_BACKGROUND_TRACKING_V1';
const SCAN_STATE_KEY = 'parcelflow.background.scan-state.v1';

type ScanEvent = { date?: string; activity?: string; location?: string; status?: string };
type ShipmentRecord = { id: string; awb: string; courier: string };
type TrackingResult = { awb: string; courier: string; status: string; scans?: ScanEvent[]; verified?: boolean };

async function request<T>(base: string, token: string, path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(base.replace(/\/+$/, '') + path, {
    ...init,
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/json',
      Authorization: 'Bearer ' + token,
      ...(init.headers || {}),
    },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || 'Tracking request failed');
  return body as T;
}

function signature(event: ScanEvent): string {
  return [event.date || '', event.location || '', event.activity || event.status || ''].join('|');
}

if (!TaskManager.isTaskDefined(TASK_NAME)) {
  TaskManager.defineTask(TASK_NAME, async () => {
    try {
      const [base, token, previousRaw, cachedRaw] = await Promise.all([
        SecureStore.getItemAsync('parcelflow.api.url'),
        SecureStore.getItemAsync('parcelflow.api.token'),
        AsyncStorage.getItem(SCAN_STATE_KEY),
        AsyncStorage.getItem('medkart.shipments.v1'),
      ]);
      if (!base || !token) return BackgroundTask.BackgroundTaskResult.Failed;

      const list = await request<{ items: ShipmentRecord[] }>(base, token, '/api/v1/shipments');
      const previous: Record<string, string[]> = previousRaw ? JSON.parse(previousRaw) : {};
      const hasBaseline = Boolean(previousRaw);
      const next: Record<string, string[]> = { ...previous };
      const items = (list.items || []).slice(0, 30);
      const existingAwbs = new Set(items.map(item => item.awb.toLowerCase()));
      let cached: { id?: string; awb?: string; courier?: string }[] = [];
      try {
        const parsed = cachedRaw ? JSON.parse(cachedRaw) : [];
        if (Array.isArray(parsed)) cached = parsed;
      } catch {
        cached = [];
      }
      for (const item of cached) {
        const awb = item.awb || item.id || '';
        if (!awb || existingAwbs.has(awb.toLowerCase()) || items.length >= 30) continue;
        try {
          const restored = await request<ShipmentRecord>(base, token, '/api/v1/shipments', {
            method: 'POST',
            body: JSON.stringify({ awb, courier: item.courier || 'Auto-detect' }),
          });
          items.push(restored);
          existingAwbs.add(awb.toLowerCase());
        } catch {
          // Keep trying the remaining cached shipments if one cannot be restored.
        }
      }

      for (let index = 0; index < items.length; index += 4) {
        const batch = items.slice(index, index + 4);
        await Promise.all(batch.map(async shipment => {
          try {
            const result = await request<TrackingResult>(
              base,
              token,
              '/api/v1/shipments/' + shipment.id + '/refresh',
              { method: 'POST' },
            );
            const scans = (result.scans || []).filter(event => event && (event.activity || event.status || event.location));
            const current = scans.map(signature);
            if (hasBaseline && previous[shipment.id]) {
              const known = new Set(previous[shipment.id]);
              for (const event of scans) {
                const eventSignature = signature(event);
                if ((event.location || '').toLowerCase().includes('jaipur') && !known.has(eventSignature)) {
                  await Notifications.scheduleNotificationAsync({
                    content: {
                      title: 'ParcelFlow — Jaipur hub update',
                      body: [shipment.awb, event.activity || event.status || 'Shipment scanned', event.date].filter(Boolean).join(' • '),
                      data: { shipmentId: shipment.id, awb: shipment.awb },
                    },
                    trigger: null,
                  });
                }
              }
            }
            next[shipment.id] = current;
          } catch {
            // A single carrier outage should not fail the whole background refresh cycle.
          }
        }));
      }
      await AsyncStorage.setItem(SCAN_STATE_KEY, JSON.stringify(next));
      return BackgroundTask.BackgroundTaskResult.Success;
    } catch {
      return BackgroundTask.BackgroundTaskResult.Failed;
    }
  });
}

export async function isBackgroundTrackingEnabled(): Promise<boolean> {
  return TaskManager.isTaskRegisteredAsync(TASK_NAME);
}

export async function enableBackgroundTracking(): Promise<void> {
  const permission = await Notifications.getPermissionsAsync();
  const finalPermission = permission.granted ? permission : await Notifications.requestPermissionsAsync();
  if (!finalPermission.granted) throw new Error('Notification permission is required for Jaipur hub alerts.');
  await Notifications.setNotificationChannelAsync('default', {
    name: 'Shipment updates',
    importance: 3,
    vibrationPattern: [0, 250, 150, 250],
  });
  const status = await BackgroundTask.getStatusAsync();
  if (status !== BackgroundTask.BackgroundTaskStatus.Available) {
    throw new Error('Android background refresh is not available on this device.');
  }
  if (!(await TaskManager.isTaskRegisteredAsync(TASK_NAME))) {
    await BackgroundTask.registerTaskAsync(TASK_NAME, { minimumInterval: 15 });
  }
}

export async function disableBackgroundTracking(): Promise<void> {
  if (await TaskManager.isTaskRegisteredAsync(TASK_NAME)) {
    await BackgroundTask.unregisterTaskAsync(TASK_NAME);
  }
}

export async function getNotificationPermission(): Promise<boolean> {
  const permission = await Notifications.getPermissionsAsync();
  return permission.granted;
}
