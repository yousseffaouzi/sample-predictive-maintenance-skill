/*
 * Test fixture for the public Greengrass Nucleus integration harness.
 * Actual IPC/authentication/authorization; only outbound MqttClient mocked.
 */

import com.aws.greengrass.dependency.State;
import com.aws.greengrass.lifecyclemanager.Kernel;
import com.aws.greengrass.mqttclient.MqttClient;
import com.aws.greengrass.mqttclient.v5.Publish;
import com.aws.greengrass.mqttclient.v5.PublishResponse;
import com.aws.greengrass.mqttclient.v5.QOS;
import com.aws.greengrass.util.Coerce;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.Map;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

import static com.aws.greengrass.ipc.IPCEventStreamService.NUCLEUS_DOMAIN_SOCKET_FILEPATH_FOR_COMPONENT;
import static com.aws.greengrass.lifecyclemanager.GreengrassService.SETENV_CONFIG_NAMESPACE;
import static com.aws.greengrass.ipc.AuthenticationHandler.SERVICE_UNIQUE_ID_KEY;
import static com.aws.greengrass.lifecyclemanager.GreengrassService.SERVICES_NAMESPACE_TOPIC;
import static com.aws.greengrass.lifecyclemanager.GreengrassService.PRIVATE_STORE_NAMESPACE_TOPIC;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

public class PdmReleasedNucleusIPC {
    private static final ObjectMapper JSON = new ObjectMapper();

    private final Path root;

    private PdmReleasedNucleusIPC(Path root) {
        this.root = root;
    }

    public static void main(String[] args) {
        try {
            if (args.length != 1 || !("anomaly_detection".equals(args[0]) || "multilabel".equals(args[0]))) {
                throw new IllegalArgumentException("expected one known formulation");
            }
            Path root = Files.createTempDirectory(Paths.get("/tmp"), "pdmgg-");
            new PdmReleasedNucleusIPC(root).qualify(args[0]);
            System.exit(0);
        } catch (Throwable t) {
            t.printStackTrace(System.err);
            System.exit(1);
        }
    }

    private Process launch(Path directory, String token, String socket, String log, String... command)
            throws Exception {
        ProcessBuilder pb = new ProcessBuilder(command);
        pb.directory(directory.toFile());
        pb.redirectErrorStream(true);
        pb.redirectOutput(directory.resolve(log).toFile());
        Map<String, String> env = pb.environment();
        env.keySet().removeIf(k -> k.startsWith("AWS_") || k.startsWith("AMAZON_")
                || k.equals("PYTHONPATH") || k.equals("SVCUID"));
        env.put("SVCUID", token);
        env.put(NUCLEUS_DOMAIN_SOCKET_FILEPATH_FOR_COMPONENT, socket);
        env.put("AWS_IOT_THING_NAME", "pdm-nucleus-fixture");
        env.put("AWS_EC2_METADATA_DISABLED", "true");
        env.put("OMP_NUM_THREADS", "2");
        env.put("OPENBLAS_NUM_THREADS", "2");
        env.put("MKL_NUM_THREADS", "2");
        return pb.start();
    }

    private void checkPublish(Publish request, String topic, String formulation, JsonNode expected)
            throws Exception {
        assertEquals(topic, request.getTopic());
        assertEquals(QOS.AT_LEAST_ONCE, request.getQos());
        JsonNode payload = JSON.readTree(request.getPayload());
        assertEquals("success", payload.path("status").asText());
        assertEquals("pdm-nucleus-fixture", payload.path("device_id").asText());
        assertEquals(formulation, payload.path("formulation").asText());
        assertTrue(payload.path("timestamp").isNumber());
        assertTrue(Double.isFinite(payload.path("timestamp").asDouble()));
        JsonNode actual = payload.path("predictions");
        assertEquals(expected.size(), actual.size());
        java.util.Iterator<String> fields = expected.fieldNames();
        while (fields.hasNext()) {
            String key = fields.next();
            assertTrue(actual.path(key).isNumber(), key);
            double ref = expected.path(key).asDouble();
            assertEquals(ref, actual.path(key).asDouble(), Math.max(1e-8, Math.abs(ref)*1e-6), key);
        }
    }

    private void qualify(String formulation) throws Exception {
        Path directory = Paths.get(System.getenv("PDM_NUCLEUS_FIXTURE")).resolve(formulation);
        Path config = directory.resolve("kernel-config.json");
        JsonNode expected = JSON.readTree(directory.resolve("expected.json").toFile());
        assertEquals(16, expected.size());
        String topic = "things/pdm-nucleus-fixture/pdm/" + formulation + "/predictions";
        System.setProperty("root", root.toAbsolutePath().toString());
        BlockingQueue<Publish> captured = new LinkedBlockingQueue<>();
        MqttClient mqtt = mock(MqttClient.class);
        when(mqtt.publish(any(Publish.class))).thenAnswer(call -> {
            captured.add(call.getArgument(0));
            return new PublishResponse();
        });
        Kernel kernel = new Kernel();
        Process process = null;
        Process probe = null;
        try {
            kernel.parseArgs("--root", root.toString(), "--component-default-user", System.getProperty("user.name"));
            Map<String, Object> configMap = JSON.readValue(config.toFile(), Map.class);
            kernel.getContext().runOnPublishQueueAndWait(
                    () -> kernel.getConfig().mergeMap(System.currentTimeMillis(), configMap));
            kernel.getContext().waitForPublishQueueToClear();
            CountDownLatch ready = new CountDownLatch(1);
            kernel.getContext().addGlobalStateChangeListener((service, previous, current) -> {
                if ("ServiceName".equals(service.getName()) && State.FINISHED.equals(current)) {
                    ready.countDown();
                }
            });
            kernel.getContext().put(MqttClient.class, mqtt);
            kernel.launch();
            assertTrue(ready.await(30, TimeUnit.SECONDS), "Nucleus fixture service not ready");
            String token = Coerce.toString(kernel.getConfig()
                    .findTopics(SERVICES_NAMESPACE_TOPIC, "ServiceName", PRIVATE_STORE_NAMESPACE_TOPIC)
                    .find(SERVICE_UNIQUE_ID_KEY));
            String socket = Coerce.toString(kernel.getConfig().getRoot()
                    .lookup(SETENV_CONFIG_NAMESPACE, NUCLEUS_DOMAIN_SOCKET_FILEPATH_FOR_COMPONENT));
            assertNotNull(token);
            assertFalse(token.isEmpty());
            assertTrue(Files.exists(Paths.get(socket)), "real Nucleus IPC socket missing");

            probe = launch(directory, token, socket, "authorization.log",
                    directory.resolve("venv/bin/python").toString(), directory.resolve("probe.py").toString());
            assertTrue(probe.waitFor(30, TimeUnit.SECONDS), "authorization probe timed out");
            assertEquals(0, probe.exitValue(), "authorization probe failed");
            assertTrue(captured.isEmpty(), "unauthorized request reached MQTT boundary");

            process = launch(directory, token, socket, "component.log",
                    "sh", directory.resolve("run.sh").toString());
            for (int i = 0; i < expected.size(); i++) {
                Publish request = captured.poll(30, TimeUnit.SECONDS);
                assertNotNull(request, "missing real IPC publication " + i);
                checkPublish(request, topic, formulation, expected.get(i));
            }
            // Java Process.destroy sends SIGTERM on this Linux-only fixture.
            process.destroy();
            assertTrue(process.waitFor(20, TimeUnit.SECONDS), "component stop timed out");
            assertEquals(0, process.exitValue(), "component did not shut down cleanly");
            int extra = 0;
            Publish request;
            while ((request = captured.poll()) != null) {
                checkPublish(request, topic, formulation, expected.get(extra % expected.size()));
                extra++;
            }
            String log = new String(Files.readAllBytes(directory.resolve("component.log")), StandardCharsets.UTF_8);
            assertTrue(log.contains("IPC initialized — publishing to: " + topic), "configuration not read");
            assertTrue(log.contains("Inference loop stopped"), "missing stop log");
            int health = 0;
            for (String line : log.split("\\R")) {
                String marker = "Sensor health: ";
                if (line.contains(marker)) {
                    JsonNode report = JSON.readTree(line.substring(line.indexOf(marker)+marker.length()));
                    assertEquals("pdm-nucleus-fixture", report.path("device_id").asText());
                    assertEquals(1, report.path("schema_version").asInt());
                    assertEquals(6, report.path("diagnostics").size());
                    health++;
                }
            }
            assertTrue(health >= 12, "missing native health reports");
            System.out.println("PASS REAL_NUCLEUS_IPC formulation=" + formulation
                    + " parity=16 extra_cycle_predictions=" + extra + " health=" + health
                    + " unauthorized_rejected=1 graceful_stop=1");
        } finally {
            if (probe != null && probe.isAlive()) {
                probe.destroyForcibly();
            }
            if (process != null && process.isAlive()) {
                process.destroyForcibly();
            }
            kernel.shutdown();
        }
    }
}
