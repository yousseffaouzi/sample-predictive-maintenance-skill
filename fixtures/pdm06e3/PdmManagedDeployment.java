/* Test-only local deployment against the official released Nucleus. */
import com.aws.greengrass.dependency.State;
import com.aws.greengrass.deployment.DeploymentQueue;
import com.aws.greengrass.deployment.DeviceConfiguration;
import com.aws.greengrass.deployment.DeploymentStatusKeeper;
import com.aws.greengrass.deployment.model.Deployment;
import com.aws.greengrass.deployment.model.LocalOverrideRequest;
import com.aws.greengrass.lifecyclemanager.Kernel;
import com.aws.greengrass.logging.impl.LogManager;
import com.aws.greengrass.logging.impl.config.LogStore;
import com.aws.greengrass.logging.impl.config.LogFormat;
import com.aws.greengrass.lifecyclemanager.GreengrassService;
import com.aws.greengrass.mqttclient.MqttClient;
import com.aws.greengrass.mqttclient.v5.Publish;
import com.aws.greengrass.mqttclient.v5.PublishResponse;
import com.aws.greengrass.mqttclient.v5.QOS;
import com.aws.greengrass.util.Coerce;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;
import static com.aws.greengrass.deployment.DeploymentStatusKeeper.DEPLOYMENT_ID_KEY_NAME;
import static com.aws.greengrass.deployment.DeploymentStatusKeeper.DEPLOYMENT_STATUS_KEY_NAME;

public class PdmManagedDeployment {
    private static final ObjectMapper JSON=new ObjectMapper();
    private static final String NAME="com.example.PdmManagedFixture";
    private static final String VERSION="1.0.0";

    public static void main(String[] args) {
        try {
            assertEquals(1,args.length);
            assertTrue(Arrays.asList("anomaly_detection","multilabel").contains(args[0]));
            new PdmManagedDeployment().qualify(args[0]);
            System.exit(0);
        } catch(Throwable t) {
            t.printStackTrace(System.err);
            System.exit(1);
        }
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


    private void deploy(Kernel kernel, LocalOverrideRequest request,
                        ConcurrentMap<String,CompletableFuture<Map<String,Object>>> waits) throws Exception {
        CompletableFuture<Map<String,Object>> future=new CompletableFuture<>();
        waits.put(request.getRequestId(),future);
        assertTrue(kernel.getContext().get(DeploymentQueue.class).offer(
            new Deployment(JSON.writeValueAsString(request),Deployment.DeploymentType.LOCAL,request.getRequestId())));
        Map<String,Object> status=future.get(100,TimeUnit.SECONDS);
        System.out.println("Local deployment terminal status: "+JSON.writeValueAsString(status));
        assertEquals("SUCCEEDED",String.valueOf(status.get(DEPLOYMENT_STATUS_KEY_NAME)));
    }

    private void waitState(GreengrassService service, State expected) throws Exception {
        long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(30);
        while(System.nanoTime()<deadline) {
            if(service.getState()==expected) return;
            assertNotEquals(State.BROKEN,service.getState());
            Thread.sleep(50);
        }
        fail("state timeout: "+service.getName()+" actual="+service.getState()+" expected="+expected);
    }

    private int drainAndCheck(BlockingQueue<Publish> captured,String topic,String kind,JsonNode expected,int start)
            throws Exception {
        int count=0;
        Publish p;
        while((p=captured.poll())!=null) {
            checkPublish(p,topic,kind,expected.get((start+count)%expected.size()));
            count++;
        }
        return count;
    }

    private void qualify(String kind) throws Exception {
        Path directory=Paths.get(System.getenv("PDM_NUCLEUS_FIXTURE")).resolve(kind);
        Path root=Files.createTempDirectory(Paths.get("/tmp"),"pdmmd-");
        JsonNode expected=JSON.readTree(directory.resolve("expected.json").toFile());
        assertEquals(16,expected.size());
        String topic="things/pdm-nucleus-fixture/pdm/"+kind+"/predictions";
        BlockingQueue<Publish> captured=new LinkedBlockingQueue<>();
        MqttClient mqtt=mock(MqttClient.class);
        when(mqtt.publish(any(Publish.class))).thenAnswer(call -> {
            captured.add(call.getArgument(0));
            return new PublishResponse();
        });
        ConcurrentMap<String,CompletableFuture<Map<String,Object>>> waits=new ConcurrentHashMap<>();
        Kernel kernel=new Kernel();
        try {
            kernel.parseArgs("--root",root.toString(),"--component-default-user",System.getProperty("user.name"));
            Map<String,Object> init=JSON.readValue(
                "{\"system\":{\"thingName\":\"pdm-nucleus-fixture\"},\"services\":{\"main\":{\"dependencies\":[\"aws.greengrass.Nucleus\"]},"
                +"\"aws.greengrass.Nucleus\":{\"configuration\":{\"deploymentPollingFrequencySeconds\":1,"
                +"\"logging\":{\"outputType\":\"FILE\",\"format\":\"JSON\",\"level\":\"INFO\",\"fileSizeKB\":10240,\"totalLogsSizeKB\":51200}}}}}",Map.class);
            kernel.getContext().runOnPublishQueueAndWait(
                () -> kernel.getConfig().mergeMap(System.currentTimeMillis(),init));
            kernel.getContext().waitForPublishQueueToClear();
            DeviceConfiguration deviceConfig=kernel.getContext().get(DeviceConfiguration.class);
            assertEquals("pdm-nucleus-fixture",Coerce.toString(deviceConfig.getThingName()),
                "Nucleus must own the fixture identity");
            assertFalse(deviceConfig.isDeviceConfiguredToTalkToCloud(),"fixture must remain offline");
            CountDownLatch ready=new CountDownLatch(1);
            kernel.getContext().addGlobalStateChangeListener((service,oldState,newState)->{
                if("DeploymentService".equals(service.getName())&&State.RUNNING.equals(newState)) ready.countDown();
            });
            kernel.getContext().put(MqttClient.class,mqtt);
            kernel.launch();
            assertFalse(deviceConfig.isDeviceConfiguredToTalkToCloud(),"Nucleus must remain offline");
            assertTrue(ready.await(30,TimeUnit.SECONDS),"DeploymentService not running");
            assertEquals(LogStore.FILE,LogManager.getRootLogConfiguration().getStore(),"native file logging required");
            assertEquals(LogFormat.JSON,LogManager.getRootLogConfiguration().getFormat(),"native JSON logging required");
            kernel.getContext().get(DeploymentStatusKeeper.class).registerDeploymentStatusConsumer(
                Deployment.DeploymentType.LOCAL,status->{
                    String id=String.valueOf(status.get(DEPLOYMENT_ID_KEY_NAME));
                    String state=String.valueOf(status.get(DEPLOYMENT_STATUS_KEY_NAME));
                    if(waits.containsKey(id)&&("SUCCEEDED".equals(state)||"FAILED".equals(state))) {
                        waits.get(id).complete(new HashMap<>(status));
                    }
                    return true;
                },"PdmManagedDeploymentFixture");
            Path local=directory.resolve("local-store");
            deploy(kernel,LocalOverrideRequest.builder().requestId("pdm-install-"+kind)
                .requestTimestamp(System.currentTimeMillis())
                .componentsToMerge(Collections.singletonMap(NAME,VERSION))
                .recipeDirectoryPath(local.resolve("recipes").toString())
                .artifactsDirectoryPath(local.resolve("artifacts").toString()).build(),waits);
            GreengrassService service=kernel.locate(NAME);
            waitState(service,State.RUNNING);
            assertNotNull(LogManager.getLogConfigurations().get(NAME),"native component logger missing");
            Path componentLog=Paths.get(LogManager.getLogConfigurations().get(NAME).getStoreName()).toAbsolutePath();
            assertTrue(componentLog.normalize().startsWith(root.toAbsolutePath()),"component log outside disposable root");
            int total=0;
            for(int cycle=0;cycle<2;cycle++) {
                for(int i=0;i<16;i++) {
                    Publish request=captured.poll(30,TimeUnit.SECONDS);
                    assertNotNull(request,"missing prediction "+cycle+"/"+i);
                    checkPublish(request,topic,kind,expected.get(i));
                    total++;
                }
                service.requestStop();
                waitState(service,State.FINISHED);
                total+=drainAndCheck(captured,topic,kind,expected,16);
                assertNull(captured.poll(750,TimeUnit.MILLISECONDS),"publication after FINISHED");
                if(cycle==0) {
                    service.requestStart();
                    waitState(service,State.RUNNING);
                }
            }
            assertTrue(Files.exists(componentLog),"managed component log missing");
            int health=0, starts=0, csvLoads=0, stops=0;
            List<JsonNode> reports=new ArrayList<>();
            for(String line:Files.readAllLines(componentLog,StandardCharsets.UTF_8)) {
                if(line.trim().isEmpty()) continue;
                JsonNode event=JSON.readTree(line);
                String message=event.path("message").asText();
                if(message.contains("IPC initialized — publishing to: "+topic)) starts++;
                if(message.contains("CsvReplaySource loaded 16 rows")) csvLoads++;
                if(message.contains("Inference loop stopped")) stops++;
                int marker=message.indexOf("Sensor health: ");
                if(marker>=0) {
                    JsonNode report=JSON.readTree(message.substring(marker+"Sensor health: ".length()));
                    assertEquals("pdm-nucleus-fixture",report.path("device_id").asText());
                    assertEquals(1,report.path("schema_version").asInt());
                    assertTrue(report.path("diagnostics").isObject());
                    assertEquals(6,report.path("diagnostics").size());
                    reports.add(report);
                    health++;
                }
            }
            assertEquals(2,starts,"expected configuration retrieval per start");
            assertEquals(2,csvLoads,"expected CSV load per start");
            assertEquals(2,stops,"expected graceful shutdown per cycle");
            assertTrue(health>=24,"missing native health logs");
            JSON.writeValue(directory.resolve("managed-health.json").toFile(),reports);
            deploy(kernel,LocalOverrideRequest.builder().requestId("pdm-remove-"+kind)
                .requestTimestamp(System.currentTimeMillis()).componentsToRemove(Collections.singletonList(NAME))
                .build(),waits);
            assertFalse(kernel.orderedDependencies().stream().anyMatch(s->NAME.equals(s.getName())),
                "component still in main dependency graph");
            assertNull(captured.poll(750,TimeUnit.MILLISECONDS),"publication after removal");
            System.out.println("PASS MANAGED_LOCAL_DEPLOYMENT formulation="+kind+
                " parity="+total+" health="+health+" install=1 restart=1 removal=1");
        } finally {
            kernel.shutdown();
            Path logs=LogManager.getRootLogConfiguration().getStoreDirectory().toAbsolutePath();
            if(logs.normalize().startsWith(root.toAbsolutePath()) && Files.isDirectory(logs)) {
                Path componentLog=logs.resolve(NAME+".log");
                if(Files.isRegularFile(componentLog)) Files.copy(componentLog,directory.resolve("managed-component.log"));
                Path nucleusLog=logs.resolve("greengrass.log");
                if(Files.isRegularFile(nucleusLog)) Files.copy(nucleusLog,directory.resolve("managed-nucleus.log"));
            }
        }
    }
}
