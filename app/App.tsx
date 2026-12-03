import React, { useEffect, useMemo, useState } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import * as SecureStore from 'expo-secure-store';
import { enableBackgroundTracking, disableBackgroundTracking, isBackgroundTrackingEnabled } from './backgroundTracking';
import {
  Alert, Keyboard, Pressable, SafeAreaView, ScrollView, StatusBar,
  StyleSheet, Text, TextInput, View,
} from 'react-native';

type Courier = 'Auto-detect' | 'Shiprocket' | 'Blue Dart' | 'Delhivery' | 'DTDC' | 'Other';
type ScanEvent = { date?: string; activity?: string; location?: string; status?: string };
type TrackingInfo = { status: string; destination: string; eta: string; verified?: boolean; origin?: string; scans?: ScanEvent[]; last_updated?: string };
type Shipment = { id: string; courier: Courier; status: string; destination: string; eta: string; demo?: boolean; serverId?: string; tracking?: TrackingInfo };
type BackendRecord = { id: string; awb: string; courier: string; tracking?: TrackingInfo | null };

async function apiRequest<T>(base: string, token: string, path: string, init: RequestInit = {}): Promise<T> {
  const cleanBase = base.endsWith('/') ? base.slice(0, -1) : base;
  const response = await fetch(cleanBase + path, {
    ...init,
    headers: { Accept: 'application/json', 'Content-Type': 'application/json', Authorization: 'Bearer ' + token, ...(init.headers || {}) },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || 'Backend request failed (' + response.status + ').');
  return body as T;
}

function fromBackend(record: BackendRecord): Shipment {
  const tracking = record.tracking || undefined;
  return {
    id: record.awb, serverId: record.id, courier: (record.courier || 'Auto-detect') as Courier,
    status: tracking?.status || 'Saved — refresh for provider tracking',
    destination: tracking?.destination || 'Awaiting provider data',
    eta: tracking?.eta || 'Not available yet', tracking,
  };
}

async function loadBackendShipments(base: string, token: string): Promise<Shipment[]> {
  const [result, cachedRaw] = await Promise.all([
    apiRequest<{ items: BackendRecord[] }>(base, token, '/api/v1/shipments'),
    AsyncStorage.getItem('medkart.shipments.v1'),
  ]);
  const merged = (result.items || []).map(fromBackend);
  const known = new Set(merged.map(item => item.id.toLowerCase()));
  let cached: Shipment[] = [];
  try {
    const parsed = cachedRaw ? JSON.parse(cachedRaw) : [];
    if (Array.isArray(parsed)) cached = parsed.filter((item: Shipment) => item && typeof item.id === 'string' && !item.demo);
  } catch {
    cached = [];
  }
  for (const item of cached) {
    const key = item.id.toLowerCase();
    if (known.has(key) || merged.length >= 30) continue;
    try {
      const restored = await apiRequest<BackendRecord>(base, token, '/api/v1/shipments', {
        method: 'POST',
        body: JSON.stringify({ awb: item.id, courier: item.courier || 'Auto-detect' }),
      });
      merged.push(fromBackend(restored));
      known.add(key);
    } catch {
      merged.push({ ...item, serverId: undefined, status: 'Saved on device — reconnect to sync' });
    }
  }
  return merged;
}

const palette = {
  bg: '#080D1B', panel: '#111A2E', panel2: '#17233B', line: '#243451',
  text: '#F3F7FF', muted: '#8EA2C3', cyan: '#52D8F2', violet: '#9B8CFF',
  green: '#57D6A0', amber: '#F7C66B',
};

const initialShipments: Shipment[] = [];

const couriers: Courier[] = ['Auto-detect', 'Shiprocket', 'Blue Dart', 'Delhivery', 'DTDC', 'Other'];

function Pill({ children, tone = 'cyan' }: { children: React.ReactNode; tone?: 'cyan' | 'green' | 'amber' }) {
  const color = tone === 'green' ? palette.green : tone === 'amber' ? palette.amber : palette.cyan;
  return <View style={[styles.pill, { borderColor: color + '55', backgroundColor: color + '14' }]}><Text style={[styles.pillText, { color }]}>{children}</Text></View>;
}

export default function App() {
  const [shipments, setShipments] = useState<Shipment[]>(initialShipments);
  const [storageReady, setStorageReady] = useState(false);
  const [serverUrl, setServerUrl] = useState('https://medkart-tracking-api.onrender.com');
  const [accessToken, setAccessToken] = useState('');
  const [backendStatus, setBackendStatus] = useState('Checking deployed backend…');
  const [connecting, setConnecting] = useState(false);
  const [backgroundEnabled, setBackgroundEnabled] = useState(false);

  useEffect(() => {
    isBackgroundTrackingEnabled().then(setBackgroundEnabled).catch(() => setBackgroundEnabled(false));
  }, []);

  useEffect(() => {
    AsyncStorage.getItem('medkart.shipments.v1')
      .then(raw => { if (raw) { const parsed = JSON.parse(raw); if (Array.isArray(parsed)) setShipments(parsed.filter((item: Shipment) => !item.demo)); } })
      .catch(() => Alert.alert('Local storage unavailable', 'Shipment list could not be restored.'))
      .finally(() => setStorageReady(true));
  }, []);

  useEffect(() => {
    if (storageReady) AsyncStorage.setItem('medkart.shipments.v1', JSON.stringify(shipments)).catch(() => Alert.alert('Save failed', 'Could not save shipments on this device.'));
  }, [shipments, storageReady]);
  useEffect(() => {
    if (!storageReady) return;
    (async () => {
      try {
        const [savedUrl, savedToken] = await Promise.all([SecureStore.getItemAsync('parcelflow.api.url'), SecureStore.getItemAsync('parcelflow.api.token')]);
        const activeUrl = (savedUrl || 'https://medkart-tracking-api.onrender.com').replace(/\/+$/, '');
        setServerUrl(activeUrl);
        if (savedToken) setAccessToken(savedToken);

        const health = await fetch(activeUrl + '/api/v1/health');
        if (!health.ok) throw new Error('Backend health check failed.');
        const healthInfo = await health.json();
        if (!healthInfo.access_configured) throw new Error('Backend access token is not configured securely on the server.');

        if (savedToken) {
          const restoredShipments = await loadBackendShipments(activeUrl, savedToken);
          setShipments(restoredShipments);
          const readyProvider = healthInfo.universal_scraper_configured ? 'Universal multi-carrier ready' : healthInfo.blue_dart_configured ? 'Blue Dart ready' : healthInfo.shiprocket_configured ? 'Shiprocket ready' : 'No courier API configured';
          setBackendStatus('Connected — ' + readyProvider);
        } else {
          const readyProvider = healthInfo.universal_scraper_configured ? 'Universal multi-carrier ready' : healthInfo.blue_dart_configured ? 'Blue Dart ready' : healthInfo.shiprocket_configured ? 'Shiprocket ready' : 'No courier API configured';
          setBackendStatus('Backend online — ' + readyProvider + '; add app access token in Settings');
        }
      } catch (error) {
        setBackendStatus(error instanceof Error ? error.message : 'Backend connection unavailable');
      }
    })();
  }, [storageReady]);

  const [awb, setAwb] = useState('');
  const [courier, setCourier] = useState<Courier>('Auto-detect');
  const [query, setQuery] = useState('');
  const [tab, setTab] = useState<'Overview' | 'Activity' | 'Settings'>('Overview');

  const filtered = useMemo(() => shipments.filter(s => s.id.toLowerCase().includes(query.toLowerCase())), [shipments, query]);
  const liveCount = shipments.filter(s => Boolean(s.tracking?.verified)).length;

  const enableAutoTracking = async () => {
    if (!serverUrl || !accessToken) { Alert.alert('Connect backend first', 'Save the backend URL and private access token before enabling automatic tracking.'); return; }
    try {
      await enableBackgroundTracking();
      setBackgroundEnabled(true);
      Alert.alert('Automatic tracking enabled', 'Android will refresh shipments in the background when its scheduler allows. Jaipur hub scan alerts are enabled. Background timing is controlled by Android and is not exact.');
    } catch (error) {
      Alert.alert('Could not enable automatic tracking', error instanceof Error ? error.message : 'Background tracking setup failed.');
    }
  };

  const disableAutoTracking = async () => {
    try {
      await disableBackgroundTracking();
      setBackgroundEnabled(false);
      Alert.alert('Automatic tracking disabled', 'Background refresh and Jaipur hub alerts have been turned off.');
    } catch (error) {
      Alert.alert('Could not disable automatic tracking', error instanceof Error ? error.message : 'Background task update failed.');
    }
  };

  const connectBackend = async () => {
    const rawBase = serverUrl.trim();
    const base = rawBase.endsWith('/') ? rawBase.slice(0, -1) : rawBase;
    const token = accessToken.trim();
    const localHttp = base === 'http://localhost' || base.startsWith('http://localhost:') || base === 'http://127.0.0.1' || base.startsWith('http://127.0.0.1:');
    if (!(base.startsWith('https://') || localHttp)) {
      Alert.alert('Secure server URL required', 'Use an HTTPS backend URL. HTTP is allowed only for localhost development.'); return;
    }
    if (token.length < 32) { Alert.alert('Access token required', 'Enter the private backend access token (at least 32 characters).'); return; }
    setConnecting(true);
    try {
      const health = await fetch(base + '/api/v1/health');
      if (!health.ok) throw new Error('Backend health check failed.');
      const healthInfo = await health.json();
      if (!healthInfo.access_configured) throw new Error('Backend access token is not configured.');
      await Promise.all([SecureStore.setItemAsync('parcelflow.api.url', base), SecureStore.setItemAsync('parcelflow.api.token', token)]);
      const restoredShipments = await loadBackendShipments(base, token);
      setShipments(restoredShipments);
      const readyProvider = healthInfo.universal_scraper_configured ? 'Universal multi-carrier ready' : healthInfo.blue_dart_configured ? 'Blue Dart ready' : healthInfo.shiprocket_configured ? 'Shiprocket ready' : 'No courier API configured';
      setBackendStatus('Connected — ' + readyProvider);
      Alert.alert('Backend connected', readyProvider + ' on the server.');
    } catch (error) {
      setBackendStatus(error instanceof Error ? error.message : 'Connection failed');
      Alert.alert('Connection failed', error instanceof Error ? error.message : 'Could not connect to backend.');
    } finally { setConnecting(false); }
  };

  const disconnectBackend = async () => {
    await disableBackgroundTracking();
    setBackgroundEnabled(false);
    await Promise.all([SecureStore.deleteItemAsync('parcelflow.api.url'), SecureStore.deleteItemAsync('parcelflow.api.token')]);
    setServerUrl('');
    setAccessToken('');
    setBackendStatus('Not connected — local-only mode');
    setShipments(current => current.filter(item => !item.serverId));
    Alert.alert('Backend disconnected', 'The app access token was removed from this device. Backend shipment records remain on the server.');
  };

  const refreshTracking = async (shipment: Shipment) => {
    if (!shipment.serverId || !serverUrl || !accessToken) { Alert.alert('Backend required', 'Connect the private backend in Settings before requesting live tracking.'); return; }
    try {
      const result = await apiRequest<{ id: string; awb: string; courier: string; status: string; destination: string; eta: string; estimated_delivery: string; verified: boolean; last_updated: string; scans: ScanEvent[] }>(serverUrl, accessToken, '/api/v1/shipments/' + shipment.serverId + '/refresh', { method: 'POST' });
      setShipments(current => current.map(item => item.serverId === shipment.serverId ? { ...item, status: result.status, destination: result.destination, eta: result.eta, tracking: { status: result.status, destination: result.destination, eta: result.eta, verified: result.verified, scans: result.scans, last_updated: result.last_updated } } : item));
      Alert.alert(result.scans?.length ? 'Tracking refreshed' : 'No verified scan yet', result.status + '\\n' + result.destination);
    } catch (error) { Alert.alert('Tracking unavailable', error instanceof Error ? error.message : 'Could not refresh tracking.'); }
  };

  const addShipment = async () => {
    const value = awb.trim().replace(/\s+/g, '');
    if (!value) { Alert.alert('Tracking number required', 'Enter an AWB or tracking number first.'); return; }
    if (shipments.some(s => s.id.toLowerCase() === value.toLowerCase())) { Alert.alert('Already added', 'This tracking number is already in your dashboard.'); return; }
    if (shipments.length >= 30) { Alert.alert('Dashboard limit reached', 'You can track up to 30 shipments. Remove one before adding another.'); return; }
    if (serverUrl && accessToken) {
      try {
        const created = await apiRequest<BackendRecord>(serverUrl, accessToken, '/api/v1/shipments', { method: 'POST', body: JSON.stringify({ awb: value, courier }) });
        const shipment = fromBackend(created);
        setShipments(current => [shipment, ...current]);
        setAwb(''); Keyboard.dismiss();
        Alert.alert('Shipment saved', 'AWB is stored on your private backend. Select Refresh tracking on the shipment card to request the latest provider scan.');
      } catch (error) { Alert.alert('Could not add shipment', error instanceof Error ? error.message : 'Backend request failed.'); }
      return;
    }
    setShipments(current => [{ id: value, courier, status: 'Local only — backend not connected', destination: 'Not available', eta: 'Not verified' }, ...current]);
    setAwb(''); Keyboard.dismiss();
    Alert.alert('Saved locally only', 'This AWB is not live-tracked. Connect the private backend in Settings to use Shiprocket tracking.');
  };

  return (
    <SafeAreaView style={styles.safe}>
      <StatusBar barStyle="light-content" />
      <ScrollView contentContainerStyle={styles.page} keyboardShouldPersistTaps="handled">
        <View style={styles.topline}>
          <View style={styles.brandMark}><Text style={styles.brandGlyph}>P</Text></View>
          <View style={{ flex: 1 }}>
            <Text style={styles.brand}>PARCELFLOW</Text>
            <Text style={styles.brandSub}>PERSONAL MULTI-COURIER TRACKER</Text>
          </View>
          <Pill tone={backendStatus.includes('Universal multi-carrier ready') || backendStatus.includes('Shiprocket ready') || backendStatus.includes('Blue Dart ready') ? 'green' : 'amber'}>{backendStatus.includes('Universal multi-carrier ready') || backendStatus.includes('Shiprocket ready') || backendStatus.includes('Blue Dart ready') ? 'LIVE READY' : backendStatus.startsWith('Connected') ? 'BACKEND ONLY' : 'PREVIEW'}</Pill>
        </View>

        <View style={styles.hero}>
          <View style={styles.orbitOne} /><View style={styles.orbitTwo} />
          <Text style={styles.eyebrow}>YOUR SHIPMENTS, ONE VIEW</Text>
          <Text style={styles.heroTitle}>Every parcel.{ '\n' }One command centre.</Text>
          <Text style={styles.heroCopy}>Track, organise and follow delivery progress from a single dashboard.</Text>
          <View style={styles.metrics}>
            <View style={styles.metric}><Text style={styles.metricValue}>{shipments.length}<Text style={styles.metricLimit}> / 30</Text></Text><Text style={styles.metricLabel}>TRACKED</Text></View>
            <View style={styles.metricDivider} />
            <View style={styles.metric}><Text style={styles.metricValue}>{liveCount}</Text><Text style={styles.metricLabel}>LIVE AWBs</Text></View>
            <View style={styles.metricDivider} />
            <View style={styles.metric}><Text style={[styles.metricValue, { color: palette.amber }]}>—</Text><Text style={styles.metricLabel}>ON THE WAY</Text></View>
          </View>
        </View>

        <View style={styles.sectionHeader}>
          <View><Text style={styles.sectionTitle}>Add a shipment</Text><Text style={styles.sectionSub}>Enter an AWB or tracking number</Text></View>
          <Text style={styles.stepLabel}>01 / TRACK</Text>
        </View>
        <View style={styles.addCard}>
          <TextInput value={awb} onChangeText={setAwb} placeholder="e.g. 12345678901" placeholderTextColor="#647895" autoCapitalize="characters" style={styles.input} returnKeyType="done" onSubmitEditing={addShipment} />
          <Text style={styles.fieldLabel}>COURIER</Text>
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.courierRow}>
            {couriers.map(c => <Pressable key={c} onPress={() => setCourier(c)} style={[styles.courierChip, courier === c && styles.courierChipActive]}><Text style={[styles.courierText, courier === c && styles.courierTextActive]}>{c}</Text></Pressable>)}
          </ScrollView>
          <Pressable style={styles.addButton} onPress={addShipment}><Text style={styles.addButtonText}>＋  Add shipment</Text></Pressable>
          <Text style={styles.helper}>Auto-detect can check thousands of courier services. Shiprocket and Blue Dart official connections are also supported when configured.</Text>
        </View>

        <View style={styles.sectionHeader}>
          <View><Text style={styles.sectionTitle}>Shipment board</Text><Text style={styles.sectionSub}>Your saved tracking numbers</Text></View>
          <Pill>{shipments.length} / 30</Pill>
        </View>
        <View style={styles.searchBox}><Text style={styles.searchIcon}>⌕</Text><TextInput value={query} onChangeText={setQuery} placeholder="Search by AWB number" placeholderTextColor="#647895" style={styles.searchInput} /></View>

        {filtered.length === 0 ? <View style={styles.empty}><Text style={styles.emptyIcon}>⌁</Text><Text style={styles.emptyTitle}>No matching shipments</Text><Text style={styles.emptyCopy}>Try another tracking number or add a shipment above.</Text></View> : filtered.map((item, index) => (
          <View key={item.id} style={styles.shipCard}>
            <View style={styles.shipTop}><View style={styles.shipIcon}><Text style={styles.shipIconText}>✈</Text></View><View style={{ flex: 1 }}><Text style={styles.awbText}>{item.id}</Text><Text style={styles.courierName}>{item.courier}</Text></View><Pill tone={item.demo || !item.tracking?.verified ? 'amber' : 'green'}>{item.demo ? 'DEMO' : item.tracking?.verified ? 'LIVE' : item.tracking ? 'UNVERIFIED' : 'LOCAL'}</Pill></View>
            <View style={styles.routeLine}><View style={styles.routeDot} /><View style={styles.routeDash} /><View style={styles.routeDotEnd} /></View>
            <View style={styles.shipBottom}><View><Text style={styles.destinationLabel}>DESTINATION / STATUS</Text><Text style={styles.destination}>{item.destination}</Text><Text style={styles.statusText}>{item.status}</Text></View><View style={{ alignItems: 'flex-end' }}><Text style={styles.destinationLabel}>EST. DELIVERY</Text><Text style={styles.eta}>{item.eta}</Text></View></View>
            {item.demo && <Text style={styles.demoNote}>Illustrative sample — not connected to a courier feed.</Text>}
            {!item.demo && <Pressable onPress={() => refreshTracking(item)} style={styles.removeButton}><Text style={styles.removeText}>↻ Refresh live tracking</Text></Pressable>}
            <Pressable onPress={() => Alert.alert('Remove shipment?', item.id, [{ text: 'Cancel', style: 'cancel' }, { text: 'Remove', style: 'destructive', onPress: async () => { if (item.serverId && serverUrl && accessToken) { try { await apiRequest(serverUrl, accessToken, '/api/v1/shipments/' + item.serverId, { method: 'DELETE' }); } catch (error) { Alert.alert('Remove failed', error instanceof Error ? error.message : 'Backend request failed.'); return; } } setShipments(current => current.filter(s => s.id !== item.id)); } }])} style={styles.removeButton}><Text style={styles.removeText}>Remove from dashboard</Text></Pressable>
          </View>
        ))}

        {tab === 'Settings' && <View style={styles.addCard}>
          <Text style={styles.sectionTitle}>Private backend connection</Text>
          <Text style={styles.helper}>The backend must be deployed with HTTPS. The access token is saved in Android encrypted storage; Shiprocket credentials remain on the server.</Text>
          <Text style={styles.fieldLabel}>BACKEND HTTPS URL</Text>
          <TextInput value={serverUrl} onChangeText={setServerUrl} autoCapitalize="none" autoCorrect={false} keyboardType="url" placeholder="https://your-private-api.example" placeholderTextColor="#647895" style={styles.input} />
          <Text style={styles.fieldLabel}>PRIVATE APP ACCESS TOKEN</Text>
          <TextInput value={accessToken} onChangeText={setAccessToken} secureTextEntry autoCapitalize="none" autoCorrect={false} placeholder="Paste backend token here" placeholderTextColor="#647895" style={styles.input} />
          <Pressable style={styles.addButton} onPress={connectBackend} disabled={connecting}><Text style={styles.addButtonText}>{connecting ? 'Connecting…' : 'Connect private backend'}</Text></Pressable>
          <Pressable onPress={disconnectBackend} style={styles.removeButton}><Text style={styles.removeText}>Disconnect this device</Text></Pressable>
          <View style={{ borderTopWidth: 1, borderTopColor: palette.line, marginTop: 14, paddingTop: 14 }}>
            <Text style={styles.sectionTitle}>Automatic tracking</Text>
            <Text style={styles.helper}>Background refresh runs on Android&apos;s schedule (minimum interval 15 minutes; actual timing may be later). New scans at a Jaipur hub can trigger a local notification. This uses the phone&apos;s battery and data.</Text>
            <Pressable style={styles.addButton} onPress={backgroundEnabled ? disableAutoTracking : enableAutoTracking}>
              <Text style={styles.addButtonText}>{backgroundEnabled ? 'Disable background refresh' : 'Enable background refresh + Jaipur alerts'}</Text>
            </Pressable>
            <Text style={styles.helper}>Background refresh: {backgroundEnabled ? 'Enabled' : 'Disabled'}</Text>
          </View>
          <Text style={styles.helper}>Connection: {backendStatus}</Text>
        </View>}
        {tab === 'Activity' && <View style={styles.addCard}>
          <Text style={styles.sectionTitle}>Verified scan activity</Text>
          {shipments.flatMap(shipment => (shipment.tracking?.scans || []).map((event, index) => (
            <View key={(shipment.serverId || shipment.id) + '-' + index} style={styles.eventRow}>
              <Text style={styles.eventAwb}>{shipment.id}</Text>
              <Text style={styles.eventTitle}>{event.activity || event.status || 'Courier scan'}</Text>
              <Text style={styles.eventMeta}>{[event.date, event.location].filter(Boolean).join(' • ')}</Text>
            </View>
          )))}
          {!shipments.some(shipment => shipment.tracking?.scans?.length) && <Text style={styles.helper}>No provider scan events yet. Refresh a saved shipment after connecting the backend.</Text>}
        </View>}
        <View style={styles.notice}><Text style={styles.noticeTitle}>Tracking integrity</Text><Text style={styles.noticeCopy}>Only a successful response from the authorised courier provider is shown as live tracking. Local-only AWBs and sample cards are not presented as verified scans or delivery estimates.</Text></View>

        <View style={styles.bottomNav}>
          {(['Overview', 'Activity', 'Settings'] as const).map(t => <Pressable key={t} onPress={() => setTab(t)} style={styles.navItem}><Text style={[styles.navIcon, tab === t && styles.navActive]}>{t === 'Overview' ? '▦' : t === 'Activity' ? '◷' : '⚙'}</Text><Text style={[styles.navText, tab === t && styles.navActive]}>{t}</Text></Pressable>)}
        </View>
        {tab === 'Settings' && <Text style={styles.navHint}>The private backend access token is stored in Android encrypted storage.</Text>}
        <Text style={styles.footer}>PARCELFLOW • PRIVATE BUILD • {new Date().getFullYear()}</Text>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: palette.bg },
  page: { padding: 20, paddingBottom: 34 },
  topline: { flexDirection: 'row', alignItems: 'center', gap: 12, marginBottom: 22 },
  brandMark: { width: 42, height: 42, borderRadius: 14, backgroundColor: '#14364B', borderWidth: 1, borderColor: '#3CCBE8', alignItems: 'center', justifyContent: 'center' },
  brandGlyph: { color: palette.cyan, fontSize: 24, fontWeight: '900' },
  brand: { color: palette.text, fontSize: 14, fontWeight: '900', letterSpacing: 2.5 },
  brandSub: { color: palette.muted, fontSize: 9, letterSpacing: 1.7, marginTop: 3 },
  pill: { borderWidth: 1, borderRadius: 30, paddingHorizontal: 10, paddingVertical: 5 },
  pillText: { fontSize: 9, fontWeight: '800', letterSpacing: 1 },
  hero: { backgroundColor: '#101F38', borderRadius: 24, borderWidth: 1, borderColor: '#29415E', padding: 22, overflow: 'hidden', marginBottom: 28 },
  orbitOne: { position: 'absolute', width: 190, height: 190, borderRadius: 100, borderWidth: 1, borderColor: '#42D8F222', right: -80, top: -65 },
  orbitTwo: { position: 'absolute', width: 130, height: 130, borderRadius: 100, borderWidth: 1, borderColor: '#9B8CFF33', right: -48, top: -35 },
  eyebrow: { color: palette.cyan, fontSize: 9, fontWeight: '800', letterSpacing: 2 },
  heroTitle: { color: palette.text, fontSize: 31, lineHeight: 37, fontWeight: '800', marginTop: 13 },
  heroCopy: { color: '#A6B8D3', fontSize: 12, lineHeight: 19, marginTop: 10, maxWidth: 270 },
  metrics: { flexDirection: 'row', alignItems: 'center', marginTop: 24, paddingTop: 18, borderTopWidth: 1, borderTopColor: '#FFFFFF16' },
  metric: { flex: 1 },
  metricValue: { color: palette.text, fontSize: 22, fontWeight: '800' },
  metricLimit: { color: palette.muted, fontSize: 12 },
  metricLabel: { color: palette.muted, fontSize: 8, letterSpacing: 1.2, marginTop: 4 },
  metricDivider: { width: 1, height: 30, backgroundColor: '#FFFFFF20', marginHorizontal: 10 },
  sectionHeader: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, marginTop: 2 },
  sectionTitle: { color: palette.text, fontSize: 17, fontWeight: '800' },
  sectionSub: { color: palette.muted, fontSize: 10, marginTop: 4 },
  stepLabel: { color: palette.violet, fontSize: 9, fontWeight: '800', letterSpacing: 1 },
  addCard: { backgroundColor: palette.panel, borderWidth: 1, borderColor: palette.line, borderRadius: 18, padding: 15, marginBottom: 27 },
  input: { height: 48, borderRadius: 11, borderWidth: 1, borderColor: '#304362', backgroundColor: '#0B1426', color: palette.text, paddingHorizontal: 13, fontSize: 14 },
  fieldLabel: { color: palette.muted, fontSize: 9, fontWeight: '800', letterSpacing: 1.2, marginTop: 16, marginBottom: 9 },
  courierRow: { gap: 7, paddingBottom: 2 },
  courierChip: { borderWidth: 1, borderColor: '#2B3C58', backgroundColor: '#0C1629', borderRadius: 30, paddingHorizontal: 11, paddingVertical: 8 },
  courierChipActive: { borderColor: palette.cyan, backgroundColor: '#16384A' },
  courierText: { color: '#9CAFCB', fontSize: 10, fontWeight: '600' },
  courierTextActive: { color: palette.cyan },
  addButton: { height: 47, backgroundColor: '#1CBCD7', borderRadius: 12, alignItems: 'center', justifyContent: 'center', marginTop: 16 },
  addButtonText: { color: '#04121F', fontWeight: '900', fontSize: 13 },
  helper: { color: '#8296B5', fontSize: 9, lineHeight: 14, marginTop: 10 },
  searchBox: { height: 43, borderRadius: 12, borderWidth: 1, borderColor: palette.line, backgroundColor: palette.panel, flexDirection: 'row', alignItems: 'center', paddingHorizontal: 12, marginBottom: 12 },
  searchIcon: { color: palette.cyan, fontSize: 23, marginRight: 8 },
  searchInput: { flex: 1, color: palette.text, fontSize: 12 },
  shipCard: { backgroundColor: palette.panel, borderWidth: 1, borderColor: palette.line, borderRadius: 17, padding: 14, marginBottom: 11 },
  shipTop: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  shipIcon: { width: 37, height: 37, borderRadius: 12, backgroundColor: '#153348', alignItems: 'center', justifyContent: 'center' },
  shipIconText: { color: palette.cyan, fontSize: 19 },
  awbText: { color: palette.text, fontSize: 11, fontWeight: '800', letterSpacing: 0.3 },
  courierName: { color: palette.muted, fontSize: 10, marginTop: 4 },
  routeLine: { flexDirection: 'row', alignItems: 'center', marginTop: 18, marginBottom: 12, paddingHorizontal: 2 },
  routeDot: { width: 8, height: 8, borderRadius: 5, backgroundColor: palette.cyan },
  routeDash: { flex: 1, borderTopWidth: 1, borderStyle: 'dashed', borderColor: '#4A6486', marginHorizontal: 5 },
  routeDotEnd: { width: 8, height: 8, borderRadius: 5, backgroundColor: palette.violet },
  shipBottom: { flexDirection: 'row', justifyContent: 'space-between', gap: 8 },
  destinationLabel: { color: '#7186A7', fontSize: 8, letterSpacing: 0.8, fontWeight: '800' },
  destination: { color: palette.text, fontSize: 11, fontWeight: '700', marginTop: 5 },
  statusText: { color: palette.cyan, fontSize: 10, marginTop: 3 },
  eta: { color: palette.text, fontSize: 10, fontWeight: '700', marginTop: 6 },
  demoNote: { color: palette.amber, fontSize: 9, marginTop: 12 },
  removeButton: { alignSelf: 'flex-end', paddingVertical: 8, paddingHorizontal: 4, marginTop: 5 },
  removeText: { color: '#A5B6D0', fontSize: 9, fontWeight: '700' },
  empty: { padding: 26, alignItems: 'center', backgroundColor: palette.panel, borderRadius: 16, borderWidth: 1, borderColor: palette.line },
  emptyIcon: { color: palette.violet, fontSize: 30 },
  emptyTitle: { color: palette.text, fontWeight: '800', marginTop: 8 },
  emptyCopy: { color: palette.muted, fontSize: 10, marginTop: 5, textAlign: 'center' },
  eventRow: { borderBottomWidth: 1, borderBottomColor: palette.line, paddingVertical: 11 },
  eventAwb: { color: palette.cyan, fontSize: 9, fontWeight: '800', letterSpacing: 0.5 },
  eventTitle: { color: palette.text, fontSize: 12, fontWeight: '700', marginTop: 5 },
  eventMeta: { color: palette.muted, fontSize: 9, marginTop: 4 },
  notice: { backgroundColor: '#1B1A2D', borderColor: '#5A4D8A', borderWidth: 1, borderRadius: 14, padding: 14, marginTop: 12 },
  noticeTitle: { color: '#C0B5FF', fontWeight: '800', fontSize: 11 },
  noticeCopy: { color: '#A8A1C7', fontSize: 10, lineHeight: 16, marginTop: 6 },
  bottomNav: { flexDirection: 'row', justifyContent: 'space-around', backgroundColor: palette.panel, borderWidth: 1, borderColor: palette.line, borderRadius: 16, paddingVertical: 12, marginTop: 22 },
  navItem: { alignItems: 'center', minWidth: 70 },
  navIcon: { color: palette.muted, fontSize: 17, marginBottom: 3 },
  navText: { color: palette.muted, fontSize: 9, fontWeight: '700' },
  navActive: { color: palette.cyan },
  navHint: { color: palette.violet, textAlign: 'center', fontSize: 10, marginTop: 9 },
  footer: { color: '#526580', fontSize: 8, textAlign: 'center', letterSpacing: 1.4, marginTop: 20 },
});
