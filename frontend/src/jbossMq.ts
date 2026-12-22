// JBoss MQ: JMS activities and a JMS connection with a JBoss provider preset.
// Keep the presets in step with JBOSS_PROVIDERS in backend/app/java_bridge.py.

export type JbossPreset = { jndiContextFactory: string; jndiProviderUrl: string; connectionFactory: string; clientJar: string };

export const JBOSS_PROVIDERS: Record<string, JbossPreset> = {
  "JBoss EAP 7/8 or WildFly (ActiveMQ Artemis)": {
    jndiContextFactory: "org.wildfly.naming.client.WildFlyInitialContextFactory",
    jndiProviderUrl: "http-remoting://localhost:8080",
    connectionFactory: "jms/RemoteConnectionFactory",
    clientJar: "bin/client/jboss-client.jar from the JBoss server",
  },
  "JBoss EAP 6 (HornetQ)": {
    jndiContextFactory: "org.jboss.naming.remote.client.InitialContextFactory",
    jndiProviderUrl: "remote://localhost:4447",
    connectionFactory: "jms/RemoteConnectionFactory",
    clientJar: "bin/client/jboss-client.jar from the JBoss server",
  },
  "JBoss AS 4/5 (JBoss MQ)": {
    jndiContextFactory: "org.jnp.interfaces.NamingContextFactory",
    jndiProviderUrl: "jnp://localhost:1099",
    connectionFactory: "ConnectionFactory",
    clientJar: "client/jbossall-client.jar from the JBoss server",
  },
};

export const JMS_PROVIDER_OPTIONS = ["Generic JMS 2.0", ...Object.keys(JBOSS_PROVIDERS)];
export const DEFAULT_JBOSS_PROVIDER = "JBoss EAP 7/8 or WildFly (ActiveMQ Artemis)";

export function isJbossConnection(config: Record<string, any> | undefined | null): boolean {
  return String(config?.provider ?? "").trim() in JBOSS_PROVIDERS;
}

/**
 * A JMS connection config after choosing a provider. Choosing a JBoss provider
 * switches the connection to JNDI and replaces JNDI values that are blank or
 * still another JBoss provider's preset; values the user typed are kept.
 */
export function applyJmsProvider(config: Record<string, any>, provider: string): Record<string, any> {
  const next: Record<string, any> = { ...config, provider };
  const preset = JBOSS_PROVIDERS[provider];
  if (!preset) return next;
  const presetValues = (key: keyof JbossPreset) => new Set(Object.values(JBOSS_PROVIDERS).map(item => item[key]));
  next.connectionFactoryType = "JNDI";
  for (const key of ["jndiContextFactory", "jndiProviderUrl", "connectionFactory"] as const) {
    const current = String(config[key] ?? "").trim();
    if (!current || current === "ConnectionFactory" || presetValues(key).has(current)) next[key] = preset[key];
  }
  return next;
}

/** The JMS connection a new activity should use: JBoss activities take only a JBoss connection; other JMS activities prefer the rest. */
export function preferredJmsConnection<T extends { type: string; config?: Record<string, any> }>(resources: T[], jboss: boolean): T | undefined {
  const jms = resources.filter(resource => resource.type === "jms");
  return jms.find(resource => isJbossConnection(resource.config) === jboss) ?? (jboss ? undefined : jms[0]);
}
