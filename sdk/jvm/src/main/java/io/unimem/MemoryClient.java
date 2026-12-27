package io.unimem;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.URI;
import java.net.URLEncoder;
import java.net.UnknownHostException;
import java.net.http.HttpTimeoutException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.apache.hc.client5.http.DnsResolver;
import org.apache.hc.client5.http.async.methods.AbstractBinResponseConsumer;
import org.apache.hc.client5.http.async.methods.SimpleHttpRequest;
import org.apache.hc.client5.http.async.methods.SimpleRequestBuilder;
import org.apache.hc.client5.http.async.methods.SimpleRequestProducer;
import org.apache.hc.client5.http.config.ConnectionConfig;
import org.apache.hc.client5.http.config.RequestConfig;
import org.apache.hc.client5.http.impl.async.CloseableHttpAsyncClient;
import org.apache.hc.client5.http.impl.async.HttpAsyncClients;
import org.apache.hc.client5.http.impl.nio.PoolingAsyncClientConnectionManager;
import org.apache.hc.client5.http.impl.nio.PoolingAsyncClientConnectionManagerBuilder;
import org.apache.hc.core5.http.ContentType;
import org.apache.hc.core5.http.HttpHeaders;
import org.apache.hc.core5.http.HttpResponse;
import org.apache.hc.core5.io.CloseMode;
import org.apache.hc.core5.reactor.IOReactorConfig;
import org.apache.hc.core5.util.TimeValue;
import org.apache.hc.core5.util.Timeout;

/** The scoped memory API served by both the local binary and HTTP gateway. */
public final class MemoryClient {
    public final LearningClient learning = new LearningClient();
    public LearningClient learning() { return learning; }
    private final URI base;
    private final String token;
    private final List<String> scopes;
    private final Duration timeout;
    private final ObjectMapper json = new ObjectMapper();
    private static final int MAX_RESPONSE_BYTES = 8 * 1024 * 1024;
    private static final Set<String> OPERATIONS = Set.of("add", "batch", "search", "profile", "reflect", "outcome", "check-action", "propose",
        "turn", "record-put", "record-search", "record-forget", "record-reap-due");
    private static final long CAPABILITIES_TTL_NANOS = TimeUnit.SECONDS.toNanos(60);

    private static boolean metadataOrLinkLocal(InetAddress address) {
        byte[] raw = address.getAddress();
        if (raw.length == 4) return raw[0] == (byte) 169 && raw[1] == (byte) 254;
        if (raw.length != 16) return false;
        boolean mapped = true;
        for (int index = 0; index < 10; index++) mapped &= raw[index] == 0;
        if (mapped && raw[10] == (byte) 0xff && raw[11] == (byte) 0xff) {
            return raw[12] == (byte) 169 && raw[13] == (byte) 254;
        }
        boolean awsMetadata = raw[0] == (byte) 0xfd && raw[1] == 0 && raw[2] == 0x0e && raw[3] == (byte) 0xc2
            && raw[14] == 0x02 && raw[15] == 0x54;
        for (int index = 4; index < 14; index++) awsMetadata &= raw[index] == 0;
        return (raw[0] == (byte) 0xfe && (raw[1] & 0xc0) == 0x80) || awsMetadata;
    }

    private static String addressName(URI uri) {
        String host = uri.getHost();
        if (host == null || host.isEmpty()) throw new IllegalArgumentException("URL requires a host");
        return normalizeHost(host);
    }

    private static String normalizeHost(String host) {
        if (host.startsWith("[") && host.endsWith("]")) host = host.substring(1, host.length() - 1);
        return host.replace("%25", "%");
    }

    private static InetAddress literalAddress(String host) {
        if (!host.contains(":") && !host.matches("[0-9.]+")) return null;
        try {
            return InetAddress.getByName(host);
        } catch (UnknownHostException ignored) {
            return null;
        }
    }

    interface AddressLookup {
        InetAddress[] resolve(String host) throws UnknownHostException;
    }

    /**
     * DNS resolution used by the connection pool. Every answer is checked at
     * connect time; unlike a pre-flight lookup, the addresses returned here are
     * the exact answers the transport dials while TLS and the Host header keep
     * the original hostname.
     */
    static final class ValidatingDnsResolver implements DnsResolver {
        private final AddressLookup lookup;

        ValidatingDnsResolver() {
            this(InetAddress::getAllByName);
        }

        ValidatingDnsResolver(AddressLookup lookup) {
            this.lookup = lookup;
        }

        public InetAddress[] resolve(String host) throws UnknownHostException {
            String normalized = normalizeHost(host);
            InetAddress literal = literalAddress(normalized);
            if (literal != null) {
                if (metadataOrLinkLocal(literal)) throw new UnknownHostException("Refusing link-local or cloud-metadata address");
                return new InetAddress[] {literal};
            }
            InetAddress[] answers = lookup.resolve(normalized);
            if (answers == null || answers.length == 0) throw new UnknownHostException(normalized);
            for (InetAddress answer : answers) {
                if (answer == null || metadataOrLinkLocal(answer)) {
                    throw new UnknownHostException("Refusing link-local or cloud-metadata address");
                }
            }
            return answers.clone();
        }

        public String resolveCanonicalHostname(String host) {
            return host;
        }
    }

    private static CloseableHttpAsyncClient sharedHttp() {
        return SharedHttp.CLIENT;
    }

    private static final class SharedHttp {
        private static final CloseableHttpAsyncClient CLIENT = create();

        private static CloseableHttpAsyncClient create() {
            ConnectionConfig connectionConfig = ConnectionConfig.custom()
                .setConnectTimeout(Timeout.ofSeconds(10))
                .setSocketTimeout(Timeout.ofSeconds(30))
                .setValidateAfterInactivity(TimeValue.ofSeconds(2))
                .setTimeToLive(TimeValue.ofMinutes(5))
                .build();
            PoolingAsyncClientConnectionManager connections = PoolingAsyncClientConnectionManagerBuilder.create()
                .setDnsResolver(new ValidatingDnsResolver())
                .setDefaultConnectionConfig(connectionConfig)
                .setMaxConnTotal(64)
                .setMaxConnPerRoute(16)
                .build();
            CloseableHttpAsyncClient client = HttpAsyncClients.custom()
                .setConnectionManager(connections)
                .setIOReactorConfig(IOReactorConfig.custom().setSoTimeout(Timeout.ofSeconds(30)).build())
                .disableCookieManagement()
                .disableAutomaticRetries()
                .disableRedirectHandling()
                .build();
            client.start();
            Runtime.getRuntime().addShutdownHook(new Thread(
                () -> client.close(CloseMode.GRACEFUL), "unimem-http-client-shutdown"));
            return client;
        }
    }

    public MemoryClient(String url, String token, String agent, List<String> context) {
        this(url, token, agent, context, Duration.ofSeconds(30));
    }
    /** Bound a complete request, including the response body, to at most 30 seconds. */
    public MemoryClient(String url, String token, String agent, List<String> context, Duration timeout) {
        if (timeout == null || timeout.isZero() || timeout.isNegative() || timeout.compareTo(Duration.ofSeconds(30)) > 0) {
            throw new IllegalArgumentException("Request timeout must be positive and at most 30 seconds");
        }
        this.timeout = timeout;
        if (url.chars().anyMatch(Character::isWhitespace)) {
            throw new IllegalArgumentException("URL must not contain whitespace");
        }
        base = URI.create(url.replaceAll("/+$", ""));
        String hostLower = base.getHost() == null ? "" : base.getHost().toLowerCase(java.util.Locale.ROOT);
        boolean local = Set.of("localhost", "127.0.0.1", "[::1]", "::1").contains(hostLower);
        if (base.getUserInfo() != null || base.getQuery() != null || base.getFragment() != null ||
            !("https".equals(base.getScheme()) || ("http".equals(base.getScheme()) && local))) {
            throw new IllegalArgumentException("Use HTTPS or loopback without embedded credentials");
        }
        InetAddress literal = literalAddress(addressName(base));
        if (literal != null && metadataOrLinkLocal(literal)) {
            throw new IllegalArgumentException("Refusing link-local or cloud-metadata address");
        }
        this.token = token;
        scopes = new ArrayList<>(context);
        if (!agent.isEmpty()) {
            scopes.removeIf(label -> label.startsWith("agent:"));
            scopes.add("agent:" + agent);
        }
    }
    public JsonNode call(String operation, ObjectNode arguments) throws IOException, InterruptedException {
        if (!OPERATIONS.contains(operation)) throw new IllegalArgumentException("Unknown memory operation");
        return request("memory", operation, arguments);
    }
    private JsonNode request(String category, String operation, ObjectNode arguments) throws IOException, InterruptedException {
        ObjectNode body = arguments.deepCopy();
        body.set("context", json.valueToTree(scopes));
        boolean read = category.equals("learning") && Set.of("capabilities", "status").contains(operation);
        String endpoint = base + "/v1/" + category + "/" + operation;
        if (read) {
            List<String> query = new ArrayList<>();
            for (String label : scopes) query.add("context=" + URLEncoder.encode(label, StandardCharsets.UTF_8));
            if (body.has("experiment_id")) {
                if (!body.get("experiment_id").isTextual()) throw new IllegalArgumentException("experiment_id must be a string");
                query.add("experiment_id=" + URLEncoder.encode(body.get("experiment_id").asText(), StandardCharsets.UTF_8));
            }
            endpoint += "?" + String.join("&", query);
        }
        URI endpointUri = URI.create(endpoint);
        long timeoutNanos = timeout.toNanos();
        long deadline = System.nanoTime() + timeoutNanos;
        SimpleRequestBuilder builder = SimpleRequestBuilder.create(read ? "GET" : "POST")
            .setUri(endpointUri)
            .setRequestConfig(RequestConfig.custom()
                .setConnectionRequestTimeout(Timeout.ofMilliseconds(Math.max(1, Math.min(5000, timeout.toMillis()))))
                .setResponseTimeout(Timeout.ofMilliseconds(Math.max(1, timeout.toMillis())))
                .build())
            .addHeader(HttpHeaders.CONTENT_TYPE, "application/json")
            .addHeader(HttpHeaders.ACCEPT, "application/json");
        if (token != null && !token.isEmpty()) builder.addHeader(HttpHeaders.AUTHORIZATION, "Bearer " + token);
        SimpleHttpRequest message = builder.build();
        if (!read) message.setBody(json.writeValueAsString(body), ContentType.APPLICATION_JSON);
        Future<byte[]> pending = sharedHttp().execute(
            SimpleRequestProducer.create(message), new BoundedResponse(deadline), null);
        try {
            byte[] raw = pending.get(timeoutNanos, TimeUnit.NANOSECONDS);
            JsonNode result = json.readTree(raw);
            if (result == null || !result.isObject()) throw new IOException("Response must be a JSON object");
            return result;
        } catch (TimeoutException e) {
            pending.cancel(true);
            throw new HttpTimeoutException("Memory request exceeded its response deadline");
        } catch (InterruptedException e) {
            pending.cancel(true);
            throw e;
        } catch (ExecutionException e) {
            throw transportFailure(e.getCause());
        }
    }

    private static IOException transportFailure(Throwable failure) {
        for (Throwable cause = failure; cause != null; cause = cause.getCause()) {
            if (cause instanceof ResponseStatusException status) {
                return new IOException("Gateway HTTP " + status.status, failure);
            }
            if (cause instanceof ResponseTooLargeException) {
                return new IOException("Response too large", failure);
            }
            if (cause instanceof ResponseDeadlineException) {
                return new HttpTimeoutException("Memory request exceeded its response deadline");
            }
        }
        if (failure instanceof IOException io) return io;
        return new IOException("Memory request failed", failure);
    }

    private static final class ResponseStatusException extends IOException {
        private final int status;
        ResponseStatusException(int status) {
            super("Gateway HTTP " + status);
            this.status = status;
        }
    }

    private static final class ResponseTooLargeException extends IOException {
        ResponseTooLargeException() { super("Response too large"); }
    }

    private static final class ResponseDeadlineException extends IOException {
        ResponseDeadlineException() { super("Memory request exceeded its response deadline"); }
    }

    private static final class BoundedResponse extends AbstractBinResponseConsumer<byte[]> {
        private final long deadline;
        private final ByteArrayOutputStream bytes = new ByteArrayOutputStream();

        BoundedResponse(long deadline) {
            this.deadline = deadline;
        }

        @Override
        protected void start(HttpResponse response, ContentType contentType) throws IOException {
            int status = response.getCode();
            if (status < 200 || status >= 300) throw new ResponseStatusException(status);
        }

        @Override
        protected int capacityIncrement() {
            return Math.max(1, Math.min(65536, MAX_RESPONSE_BYTES + 1 - bytes.size()));
        }

        @Override
        protected void data(ByteBuffer source, boolean endOfStream) throws IOException {
            if (System.nanoTime() - deadline >= 0) throw new ResponseDeadlineException();
            int length = source.remaining();
            if (length > MAX_RESPONSE_BYTES - bytes.size()) throw new ResponseTooLargeException();
            byte[] chunk = new byte[length];
            source.get(chunk);
            bytes.writeBytes(chunk);
        }

        @Override
        protected byte[] buildResult() {
            return bytes.toByteArray();
        }

        @Override
        public void releaseResources() {
            bytes.reset();
        }
    }

    /** Learning is explicitly negotiated; incompatible peers never receive legacy fallbacks. */
    public final class LearningClient {
        private JsonNode capabilitiesCache;
        private long capabilitiesFetchedAt;

        public synchronized void invalidateCapabilities() {
            capabilitiesCache = null;
            capabilitiesFetchedAt = 0;
        }

        private synchronized JsonNode cachedCapabilities() {
            if (capabilitiesCache != null && System.nanoTime() - capabilitiesFetchedAt < CAPABILITIES_TTL_NANOS) {
                return capabilitiesCache.deepCopy();
            }
            return null;
        }

        private synchronized void cacheCapabilities(JsonNode capabilities) {
            capabilitiesCache = capabilities.deepCopy();
            capabilitiesFetchedAt = System.nanoTime();
        }

        private JsonNode checked(String operation, ObjectNode body) throws IOException, InterruptedException {
            JsonNode value = request("learning", operation, body);
            if (!"unimem.learning.v1".equals(value.path("schema").asText())) {
                throw new IOException("Peer does not support unimem.learning.v1");
            }
            return value;
        }
        public JsonNode capabilities() throws IOException, InterruptedException {
            JsonNode cached = cachedCapabilities();
            if (cached != null) return cached;
            JsonNode capabilities = checked("capabilities", json.createObjectNode());
            if (!capabilities.path("operations").isArray()) throw new IOException("Invalid learning capabilities");
            cacheCapabilities(capabilities);
            return capabilities.deepCopy();
        }
        public JsonNode call(String operation, ObjectNode body) throws IOException, InterruptedException {
            if (operation.equals("capabilities")) {
                invalidateCapabilities();
                return capabilities();
            }
            if (!Set.of("configure", "assign", "delivery", "outcome", "run", "status", "rollback").contains(operation)) {
                throw new IllegalArgumentException("Unknown learning operation");
            }
            boolean supported = false;
            for (JsonNode op : capabilities().path("operations")) if (operation.equals(op.asText())) supported = true;
            if (!supported) throw new IOException("Peer does not support learning " + operation);
            try {
                return checked(operation, body);
            } catch (IOException | InterruptedException | RuntimeException failure) {
                invalidateCapabilities();
                throw failure;
            }
        }
        public JsonNode configure(String mode, ObjectNode options) throws IOException, InterruptedException {
            return call("configure", options.deepCopy().put("mode", mode));
        }
        public JsonNode assign(String occasion, List<String> ids, ObjectNode options) throws IOException, InterruptedException {
            ObjectNode body = options.deepCopy().put("occasion_id", occasion);
            body.set("memory_ids", json.valueToTree(ids));
            return call("assign", body);
        }
        public JsonNode delivery(String occasion, List<String> ids, String experiment) throws IOException, InterruptedException {
            ObjectNode body = json.createObjectNode().put("occasion_id", occasion).put("experiment_id", experiment);
            body.set("memory_ids", json.valueToTree(ids));
            return call("delivery", body);
        }
        public JsonNode outcome(String occasion, ObjectNode outcome, String experiment) throws IOException, InterruptedException {
            if (outcome.size() != 1 || !(outcome.has("succeeded") || outcome.has("reward") || outcome.has("metrics"))) {
                throw new IllegalArgumentException("Exactly one learning outcome required");
            }
            return call("outcome", outcome.deepCopy().put("occasion_id", occasion).put("experiment_id", experiment));
        }
        public JsonNode run(ObjectNode options) throws IOException, InterruptedException { return call("run", options); }
        public JsonNode status() throws IOException, InterruptedException { return call("status", json.createObjectNode()); }
        public JsonNode status(String experiment) throws IOException, InterruptedException {
            return call("status", json.createObjectNode().put("experiment_id", experiment));
        }
        public JsonNode rollback(String reason, ObjectNode options) throws IOException, InterruptedException {
            return call("rollback", options.deepCopy().put("reason", reason));
        }
    }

    public JsonNode add(String text) throws IOException, InterruptedException {
        return call("add", json.createObjectNode().put("text", text).put("local", true));
    }
    public JsonNode search(String query) throws IOException, InterruptedException {
        return call("search", json.createObjectNode().put("query", query));
    }
    public JsonNode profile(String query) throws IOException, InterruptedException {
        return call("profile", json.createObjectNode().put("query", query));
    }
    public JsonNode reflect(String query, String occasion, int budget) throws IOException, InterruptedException {
        return call("reflect", json.createObjectNode().put("query", query).put("occasion_id", occasion).put("budget", budget));
    }
    public JsonNode outcome(String occasion, boolean succeeded) throws IOException, InterruptedException {
        return call("outcome", json.createObjectNode().put("occasion_id", occasion).put("succeeded", succeeded));
    }
    /** Report a graded outcome in [0, 1], realized by the gateway's audited randomized rounding. */
    public JsonNode outcomeReward(String occasion, double reward) throws IOException, InterruptedException {
        if (!(reward >= 0.0 && reward <= 1.0)) {
            throw new IllegalArgumentException("reward must be a finite number between 0 and 1");
        }
        return call("outcome", json.createObjectNode().put("occasion_id", occasion).put("reward", reward));
    }
    /** Report named measurements that the store's configured utility scores into a reward. */
    public JsonNode outcomeMetrics(String occasion, Map<String, Double> metrics) throws IOException, InterruptedException {
        if (metrics == null || metrics.isEmpty() || metrics.size() > 64
            || metrics.values().stream().anyMatch(v -> v == null || !Double.isFinite(v))) {
            throw new IllegalArgumentException("metrics must hold 1 to 64 finite numbers");
        }
        ObjectNode body = json.createObjectNode().put("occasion_id", occasion);
        ObjectNode values = body.putObject("metrics");
        new TreeMap<>(metrics).forEach(values::put);
        return call("outcome", body);
    }
    public JsonNode putRecord(ObjectNode record) throws IOException, InterruptedException {
        return call("record-put", json.createObjectNode().set("record", record));
    }
    public JsonNode searchRecords(String query, int limit) throws IOException, InterruptedException {
        return searchRecords(query, limit, false);
    }
    /** Read the newest matching writes first for polling and reconciliation. */
    public JsonNode searchRecords(String query, int limit, boolean tail) throws IOException, InterruptedException {
        ObjectNode body = json.createObjectNode().put("query", query).put("limit", limit);
        if (tail) body.put("tail", true);
        return call("record-search", body);
    }
    public JsonNode forgetRecord(String id, String reason) throws IOException, InterruptedException {
        return call("record-forget", json.createObjectNode().put("id", id).put("reason", reason));
    }
    /** Erase a bounded batch of due roots and their dependents; hosted use requires admin scope. */
    public JsonNode reapDueRecords(int limit) throws IOException, InterruptedException {
        if (limit < 1 || limit > 100) throw new IllegalArgumentException("Expiration batch must be in 1..100");
        return call("record-reap-due", json.createObjectNode().put("limit", limit));
    }
    public JsonNode reapDueRecords() throws IOException, InterruptedException {
        return reapDueRecords(16);
    }
    /** Capture and retrieve in one request; session, query and context remain pinned. */
    public JsonNode turn(String session, String query, ObjectNode options) throws IOException, InterruptedException {
        ObjectNode body = options.deepCopy();
        body.put("session_id", session).put("query", query);
        return call("turn", body);
    }
    public JsonNode turn(String session, String query) throws IOException, InterruptedException {
        return turn(session, query, json.createObjectNode());
    }
}
