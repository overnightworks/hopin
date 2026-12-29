// Vitest's custom coverage provider for the pilot: vitest-monocart-coverage stores the raw V8 records, and Vitest's
// own reports and thresholds are still written, which the package alone replaces with Monocart's.
import coverageV8 from "@vitest/coverage-v8";
import monocart from "vitest-monocart-coverage";

const { prototype: v8Provider } = (await coverageV8.getProvider()).constructor;

export default {
    ...monocart,
    async getProvider() {
        const provider = await monocart.getProvider();
        const initialize = provider.initialize.bind(provider);
        provider.initialize = async (context) => {
            const { reporter } = context.config.coverage;
            await initialize(context);
            provider.generateReports = async (coverageMap, allTestsRun) => {
                await provider.coverageReport.generate();
                provider.options = { ...provider.options, reporter };
                await v8Provider.generateReports.call(provider, coverageMap, allTestsRun);
            };
        };
        return provider;
    },
};
