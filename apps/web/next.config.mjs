/** @type {import('next').NextConfig} */
const disableEvalDevtoolPluginName = 'DisableEvalDevtoolForPdfJsPlugin';

const nextConfig = {
  output: process.env.PAPER_TOOL_STATIC_EXPORT === '1' ? 'export' : undefined,
  experimental: {
    typedRoutes: false,
  },
  webpack(config, { dev, isServer }) {
    if (dev && !isServer) {
      config.plugins.push({
        apply(compiler) {
          compiler.hooks.afterEnvironment.tap(disableEvalDevtoolPluginName, () => {
            // PDF.js' bundled runtime is not compatible with eval-based devtool output.
            compiler.options.devtool = 'source-map';
          });
        },
      });
    }

    return config;
  },
};

export default nextConfig;
