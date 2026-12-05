import createNextIntlPlugin from "next-intl/plugin";
const withNextIntl = createNextIntlPlugin("./i18n/request.ts");
export default withNextIntl({reactStrictMode:true,distDir:process.env.YEP_NEXT_DIST_DIR??".next"});
