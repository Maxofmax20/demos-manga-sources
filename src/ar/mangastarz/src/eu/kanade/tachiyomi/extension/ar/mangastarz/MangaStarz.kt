package eu.kanade.tachiyomi.extension.ar.mangastarz

import eu.kanade.tachiyomi.multisrc.madara.Madara
import eu.kanade.tachiyomi.source.model.SManga
import keiyoushi.annotation.Source
import keiyoushi.lib.randomua.UserAgentType
import keiyoushi.lib.randomua.setRandomUserAgent
import keiyoushi.network.rateLimit
import okhttp3.Dns
import okhttp3.Headers
import okhttp3.OkHttpClient
import java.net.Inet4Address
import java.net.InetAddress
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.time.Duration.Companion.milliseconds

@Source
abstract class MangaStarz : Madara() {
    // Cloudflare currently advertises IPv6 endpoints that are unreachable on some mobile
    // networks. Prefer IPv4 for this source while retaining the normal DNS fallback.
    // The site moved starzmanga.com -> .net -> .org (301 chain); cover all hosts.
    // .github/workflows/mangastarz-autoupdate.yml follows future moves automatically.
    override fun OkHttpClient.Builder.configureClient(): OkHttpClient.Builder = apply {
        // Bulk library updates fired unthrottled requests and Cloudflare
        // started challenging mid-run, surfacing as "No chapters found"
        // for the tail of the list. 2/s still tripped it on a throttled
        // IP, so pace at 1 request per 1.5s like Team X.
        rateLimit(1, 1500.milliseconds, interval = 1500.milliseconds)
        dns(object : Dns {
            override fun lookup(hostname: String): List<InetAddress> {
                val addresses = Dns.SYSTEM.lookup(hostname)
                if (!hostname.equals("starzmanga.org", ignoreCase = true) &&
                    !hostname.equals("starzmanga.net", ignoreCase = true) &&
                    !hostname.equals("starzmanga.com", ignoreCase = true)
                ) {
                    return addresses
                }
                val ipv4 = addresses.filterIsInstance<Inet4Address>()
                return ipv4.ifEmpty { addresses }
            }
        })
    }

    // starzmanga.org answers manga pages with a Cloudflare challenge to generic
    // clients; send browser headers like a real mobile browser.
    override fun Headers.Builder.configureHeaders(): Headers.Builder = apply {
        setRandomUserAgent(UserAgentType.MOBILE, filterInclude = listOf("Chrome"))
        set("Accept-Language", "ar,en;q=0.9")
    }

    override fun getMangaUrl(manga: SManga): String = super.getMangaUrl(manga)

    override val chapterDateFormat = DateTimeFormatter.ofPattern("d MMMM، yyyy", Locale.forLanguageTag("ar"))
}
