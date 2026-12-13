async (base, expectedPath) => {
    const instance = new URL(base);
    if (location.origin !== instance.origin || location.pathname !== expectedPath ||
        !location.pathname.startsWith(instance.pathname)) {
        return {reason: "tab_site_changed"};
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 4500);
    try {
        const response = await fetch(new URL("entity", instance), {
            headers: {Accept: "application/json"},
            credentials: "omit",
            redirect: "manual",
            signal: controller.signal
        });
        if (response.type === "opaqueredirect" || response.status >= 300 && response.status < 400) {
            return {reason: "entity_redirected"};
        }
        if (!response.ok) return {reason: `entity_http_${response.status}`};
        if (!/(?:\/json|\+json)\b/i.test(response.headers.get("content-type") || "")) {
            return {reason: "entity_not_json"};
        }
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let length = 0;
        let json = "";
        while (true) {
            const chunk = await reader.read();
            if (chunk.done) break;
            length += chunk.value.length;
            if (length > 1024 * 1024) {
                void reader.cancel().catch(() => {});
                return {reason: "entity_too_large"};
            }
            json += decoder.decode(chunk.value, {stream: true});
        }
        try {
            const version = JSON.parse(json + decoder.decode())?.version;
            const scalar = (value) => typeof value === "number" || typeof value === "string" && value.length <= 128
                ? value : null;
            return {version: {
                acumaticaBuildVersion: scalar(version?.acumaticaBuildVersion),
                databaseVersion: scalar(version?.databaseVersion)
            }};
        } catch {
            return {reason: "entity_invalid_json"};
        }
    } catch (error) {
        return {reason: error.name === "AbortError" ? "entity_timeout" : "entity_unavailable"};
    } finally {
        clearTimeout(timer);
    }
}
