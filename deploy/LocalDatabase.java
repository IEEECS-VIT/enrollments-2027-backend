import org.eclipse.jetty.server.Server;
import org.eclipse.jetty.server.ServerConnector;
import software.amazon.dynamodb.services.local.main.ServerRunner;

// DynamoDB Local 3.3.2 has no CLI bind-address option. Restrict its Jetty
// connector before startup so only FastAPI is reachable outside the container.
// Fail closed if a future DynamoDB Local upgrade changes the embedded server.
public class LocalDatabase {
    public static void main(String[] args) throws Exception {
        var db = ServerRunner.createServerFromCommandLineArgs(args);
        var field = db.getClass().getDeclaredField("server");
        field.setAccessible(true);
        var server = (Server) field.get(db);
        for (var connector : server.getConnectors()) {
            ((ServerConnector) connector).setHost("127.0.0.1");
        }
        db.start();
        db.join();
    }
}
