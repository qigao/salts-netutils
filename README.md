# SaltsNet

**Protocol and network tooling built on the Salts C11 systems foundation.**

SaltsNet extends [Salts](https://github.com/qigao/salts) with reusable networking and protocol components while preserving the same explicit ownership, bounded progress, lifecycle, and error semantics.

Transport/session primitives come from `Salts::CNet`; protocol type metadata comes from `Salts::CMeta`. SaltsNet does not create a second hidden networking runtime, event loop, or compatibility layer.

**Tags:** C11 · networking · protocols · ICE · STUN · TURN · SNMP · LDAP · SMTP · IMAP · proxy

## Built on Salts

SaltsNet inherits the following foundations instead of reimplementing them:

- **CNet** for transport/session ownership, TLS, polling, connection progress, and deterministic shutdown.
- **CMeta** for protocol enums, descriptors, and shared typed metadata.
- **NativeIO / Platform** for native asynchronous I/O and platform abstraction.
- **CFlow** when a caller explicitly needs dataflow, demand propagation, scheduling, or higher-level composition.

The default model stays caller-driven: the owner that creates a networking component is responsible for progressing the underlying CNet runtime and for completing deterministic shutdown.

## Role in the ecosystem

```text
Salts
  ├── salts-utils        DataBind, utilities, parsers, QueryVM, crypto, FS/process
  └── salts-net          protocol/network extensions

salts-net
  └── feeds higher-level transports and adapters used by CHTTP,
      TurboFlow, Flowie, and other ecosystem projects
```

SaltsNet is the **network extension layer**. It is intentionally separate from HTTP application services, storage, workflow engines, and product-specific session state.

## Modules

| Slate target | Responsibility |
| --- | --- |
| `SaltsICE` | STUN, TURN, and ICE |
| `SaltsSNMP` | SNMP client and protocol codec |
| `saltsnet_snmp_support` | MIB schema compilation, X.509 parsing, and crypto helpers |
| `ldap_client` | LDAP client |
| `SaltsEmail` | SMTP, POP3, and IMAP clients |
| `mime_parser` | MIME parsing |
| `saltsnet_uri_parser` | URI parsing component used by MIME |
| `SaltsLB` | CNet connection load balancing |
| `SaltsTCPProxy` | TCP/TLS proxying |

The URI parser is a concrete package component, but it is not a top-level ecosystem layer or architectural pillar.

Cryptographic and certificate support is recorded per protocol in the
[compatibility matrix](docs/CRYPTO_COMPATIBILITY_MATRIX.md).

### ASN.1 ownership

SNMP, LDAP, USM, and X.509 consume `Salts::ASN1` directly. SaltsNet no longer
ships its former `asn1_value_t` tree, BER/DER scanner/encoder, compatibility
headers, or `SaltsNet::Asn1Parser` target. The MIB grammar remains in
`saltsnet_snmp_support` because it parses ASN.1 schema text rather than BER/DER
values. This keeps one bounded codec and one owned value-tree contract in the
stack; downstream code that used the removed low-level SaltsNet API must link
`Salts::ASN1` and use `salts_asn1_value` directly. Rollback requires pinning the
previous SaltsNet SDK together with its matching Salts version.

## Runtime model

SaltsNet keeps CNet's explicit caller-driven ownership model:

- the creating thread/runtime owner progresses `cnet_poll()`;
- shutdown is explicit and deterministic;
- request/admission state is bounded;
- no secondary event loop is created behind the caller's back;
- protocol metadata reuses CMeta instead of defining a parallel reflection/type system.

LB and TCP proxy callbacks run inside their owner's progress operation. Recursive
poll, stop, destroy, or listener mutation returns `SALTS_EBUSY` before changing
admission or shutdown state. Read-only port queries remain available; defer
lifecycle work until the outer call returns. This is an owner-local reentrancy
guard, not synchronization for concurrent callers. The callback regressions
exercise real TCP forwarding. SG hosting has its own explicit API below;
the remaining integration work is tracked in
[#49](https://github.com/qigao/salts-net/issues/49).

Use CFlow only when the application genuinely needs graph composition, demand propagation, structured scheduling, or another CFlow execution surface.

### CNet 2.3 protocol clients

Email (SMTP/POP3/IMAP) and LDAP keep one caller-driven TCP/TLS connection.
Each connect episode owns a CNet 2.3 Manager with one record and one connection
credit. The progress caller initializes it, reserves the observer attachment,
and connects through `cnet_manager_connect`. Admission failure retires the
reservation; a live connection retires only on its real CNet terminal. After
poll returns, manager advance recycles the attachment and destroys the drained
manager before a new episode can reuse protocol state. The client and callback
storage outlive that sequence. Close/destroy failure retains them for cleanup.
No extra thread, backend observe, connection pool or automatic replay is added.

Transport CONNECTED still does not authorize application commands: Email owns
greeting, STARTTLS and configured authentication; LDAP owns Bind results.
SMTP DATA and LDAP mutations are not retried by the transport. SNMP retains its
configured UDP request retransmission and response-ID/security validation; ICE
retains its CNet 2.3 Datagram send tags, receive demand and protocol retry rules.
CNet Manager only accepts TCP/TLS, so applying it to UDP would reject valid
SNMP traffic. This uses the existing Salts::CNet dependency and preserves public
client configuration and signatures. Rollback is internal to the transport;
finish active connections before replacing the library.

Formal regressions cover Email admission rollback and repeated connection-slot
reuse, SMTP/POP3/IMAP exchanges and TLS rejection, LDAP rejected Bind followed
by explicit Unbind/reconnect, and SNMP byte-identical bounded retransmission.
The independent installed C11/C++17 consumers link Email, LDAP and SNMP and
exercise their public lifecycles, including invalid Email authority rejection.

### Native SG TCP proxy

[`salts_tcp_proxy_sg.h`](tproxy/include/salts_tcp_proxy_sg.h) adds opt-in
1/2/4 Owner hosting to `SaltsTCPProxy`. Existing `salts_tcp_proxy_*`
objects remain caller-thread-owned. The SG host owns one Salts
`native_io_sharded` and one external CNet client/manager per Owner; it reuses
the existing SOCKS5, HTTP CONNECT, authentication and forwarding implementation.

The controller calls `salts_tcp_proxy_sg_poll`. Each round dispatches a short
task to every SG Owner and joins all admitted tasks. Each task observes its
leased backend exactly once, routes the entire batch with
`cnet_sg_host_route_batch`, then advances CNet and manager retirement. Idle
polls wait in 1 ms controller intervals up to the requested timeout. This is
explicit caller-driven progress on NativeIO's existing Owner threads; it adds
no Actor, scheduler, backend, or independent progress thread.

Owner 0 owns the ingress listener. A detached accept is placed exactly once
using the CNet owner-placement policy. ROUND_ROBIN and LOWEST_PRESSURE consume
bounded credit snapshots. EXPLICIT and STRICT_KEY do not move a child to a
different Owner when the selected Owner is full. STRICT_KEY's callback runs on
ingress before protocol I/O, so its application key must already be known from
the accepted peer/application context. Selection/reservation errors reject that
child and are returned by poll; all dispatched Owners still finish their round.

Every accepted child reserves a credit in the destination's `cnet_handoff`.
Same-Owner admission directly reserves/adopts a manager attachment and never
enters the handoff queue. Remote admission publishes the detached stream and
ticket; only its final Owner takes/adopts them and begins protocol processing.
The controller always schedules all Owners again, so publication requires no
separate wake task. Successful publish transfers the accepted stream; failure
closes it and releases its reservation. A manager context hold covers both
tunnel sides. Only manager recycle, after real terminals and context retirement,
returns the credit and frees the session slot. A successful send does not retire
a tunnel, and connection failure does not replay DATA or choose another upstream.

Capacities in `salts_tcp_proxy_config_t` apply **per Owner**. Each Owner allocates
`session_capacity` protocol sessions, twice that many physical CNet connections,
and `4 * session_capacity + 1` NativeIO endpoint slots (CNet reserves two endpoint
slots per connection, plus ingress listener space). Its backend request budget
is `request_capacity + 1`; handoff queue capacity is positive and cannot exceed
session capacity. The SG task queue must be a positive power of two. Endpoint
selection counters are local to the final Owner; least-inflight is not a global
cross-Owner balancing metric. No new library dependency is introduced.

For example, initialize an SG host with per-Owner limits:

```c
#include <salts_tcp_proxy_sg.h>

salts_tcp_proxy_config_t proxy = salts_tcp_proxy_config_default();
salts_tcp_proxy_sg_config_t sg = salts_tcp_proxy_sg_config_default();
proxy.protocol = SALTS_PROXY_PROTOCOL_SOCKS5;
proxy.session_capacity = 64;
sg.owner_count = 4;
sg.handoff_queue_capacity = 16;
sg.placement = CNET_OWNER_PLACE_LOWEST_PRESSURE;
salts_tcp_proxy_sg_t *host = NULL;
int status = salts_tcp_proxy_sg_create(&proxy, &sg, &host);
```

On success, call `salts_tcp_proxy_sg_listen(host, address, port)` and drive poll
from one controller. Check every return value; `SALTS_ENOBUFS` admission rejects
one child while retaining the host. Configuration strings/endpoint entries are
copied. Callback user data is borrowed until destroy. Access/route callbacks run
on final Owners and may overlap across Owners: shared mutable callback state
needs application synchronization. `salts_tcp_proxy_sg_current_owner` is the
callback-safe ownership query; other host APIs reject callback reentry with
`SALTS_EBUSY`. Control calls must never overlap, including port/stat queries.

Stop seals admission after the previous round has joined, drains queued
streams, closes sessions/listener, routes cancellation terminals, retires
contexts, releases host leases and shuts down SG. The configured shutdown
timeout is one budget for the whole drain. A failed stop keeps ownership for
retry; it may report an earlier progress error even when the `stopped` snapshot
is true. Destroy requires completed stop. Normally create failure leaves a null
handle; if rollback fails, its nonnull cleanup handle still requires stop/destroy.
Never discard a retained handle or reclaim callback data after failed teardown.

The design chooses explicit short SG rounds over a separate SaltsNet worker loop
to preserve one observe authority and bounded publish/drain ownership. Its cost
is per-round dispatch/join and per-Owner memory replication; no throughput or
latency improvement is claimed without benchmarks. Migration is opt-in through
the new header/API; applications can keep the existing single-Owner API or
return to it after fully draining/destroying an SG host. Rebuild consumers with
matching headers/libraries; live sessions cannot move between these models.

Formal proxy tests cover real 1/2/4 Owner forwarding, callback affinity and
reentry, fragmented/authenticated handshakes, pinned-Owner exhaustion/reuse,
lowest-pressure placement, mixed slow/refused/healthy sessions and drain credits.
The installed C11/C++17 consumers also exercise SG creation and teardown using
only installed public targets. Cross-platform SG execution and broader
protocol/dependency and performance qualification remain open.

### Native SG LB ownership

[`salts_lb_sg.h`](lb/include/salts_lb_sg.h) adds opt-in 1/2/4 Owner LB hosting.
LB SG uses one frontend ingress on Owner 0 and an explicit worker-listener
port per Owner. Applications register workers for each Owner/group they serve;
worker placement is fixed by that port, while detached frontend accepts use the
configured CNet Owner policy once. Workers remain remote business destinations,
not Owner identifiers. Group routing and SESSION/REQUEST pairing stay local to
the final Owner. Missing compatible workers retain the existing bounded wait;
there is no cross-Owner worker borrowing, request replay or automatic relocation.
This is an additive deployment choice; existing single-Owner LB ports and APIs
retain their behavior. Reverting requires draining the SG host and reconnecting
peers to the original single-Owner endpoints.

For example, configure a two-Owner LB with room for both peer roles:

```c
#include <salts_lb_sg.h>

salts_lb_config_t lb = salts_lb_config_default();
salts_lb_sg_config_t sg = salts_lb_sg_config_default();
lb.connection_capacity = 64; /* Combined workers + frontends, per Owner. */
sg.owner_count = 2;
sg.handoff_queue_capacity = 16;
salts_lb_sg_t *host = NULL;
int status = salts_lb_sg_create(&lb, &sg, &host);
```

Check creation, then open `salts_lb_sg_listen` once and
`salts_lb_sg_accept_workers(host, owner, address, port)` for each Owner. Query
the bound frontend/worker ports, connect workers to their intended Owner's port,
and drive `salts_lb_sg_poll` from one controller. All control calls, including
port/stats reads, must not overlap; callback reentry returns `SALTS_EBUSY`.
Use `salts_lb_sg_current_owner` inside route/filter/frame callbacks, and make
shared callback data safe for concurrent final Owners. Worker destination
selection (`worker_policy`) remains separate from frontend Owner placement.
The backend budget is `2 * connection_capacity + 2` endpoints and
`request_capacity + 2` requests per Owner, including both listener allowances.
Check stop/destroy errors and retain the handle for retry until teardown succeeds.

LB and TCP proxy share a private SG host implementation linked into their own
components. It owns NativeIO leases, bounded frontend handoff and controller
rounds; protocol adapters own their existing state machines and CNet managers.
One LB connection, frontend or worker, reserves one destination credit until
manager terminal/context retirement. Worker and frontend credits share the
per-Owner connection bound. Successful handoff transfers the detached stream;
failure closes it and returns its reservation. Stop joins admission producers,
seals queues, drains connections/listeners and releases leases before backend
shutdown. Callback users remain borrowed through completed destruction.

The current SDK batch router accepts one listener. Owner 0 can have both LB
listeners, so the host identifies worker-accept completions by the submitted
generation-safe request identity and routes those through the SDK worker
listener route first. It routes the remaining batch once with the frontend
listener and protocol client, preserving remaining batch order and never observing twice or
rerouting SG-owned completions. Other Owners use the same path with no frontend
listener. Tests must cover concurrent accept completions and cancellation of
both listeners. Sharing this internal host avoids separate proxy/LB shutdown
implementations; it introduces no public generic runtime or new dependency.

LB regression tests cover 1/2 Owner SESSION forwarding, 4 Owner REQUEST reuse
with fragmented registration/responses, callback affinity/reentry, shared
worker/frontend capacity, pinned-Owner rejection/reuse, initialization rollback,
dual-listener cancellation and slow-registration/worker-disconnect isolation.
The formal [`sg_pipeline_test.c`](tproxy/tests/sg_pipeline_test.c) additionally drives
two independent two-Owner hosts in a SOCKS5 Proxy -> LB -> Worker chain. It
checks healthy forwarding while another worker stalls then disconnects, distinct
runtime Owner identities, no replay and exact terminal/context credit drain.
This does not qualify TLS or every other SaltsNet protocol dependency.

### SG performance baseline

[`benchmark_salts_tcp_proxy_sg.c`](tproxy/tests/benchmark_salts_tcp_proxy_sg.c)
measures four persistent loopback SOCKS5 tunnels on 1/2/4 Owners. Each of 64
samples completes 16 sequential 256-byte echo roundtrips per client (64
operations and 16,384 payload bytes per sample). Payload counts once per
roundtrip, not both wire directions. Creation, handshakes, a verified warm-up
exchange and teardown are outside the timed block. Controller/fixture wake,
SG dispatch/join and payload verification remain inside it. Every received
payload is checked, and terminal credits must drain after the run.

Run the benchmark with the same SDKs and compiler as the native release tests.

```sh
slate test --preset benchmark --label benchmark
```

For Windows MSVC, use `msvc-benchmark`. The benchmark preset has its own build
directory. Ordinary test runs omit the benchmark and CI imposes no timing
threshold.

Local result after sharing the SG host, 2026-10-10: AMD Ryzen 9 7940HX (16 cores / 32 logical
processors), Windows 11 build 26200, MSVC 19.44.35217 Release
(`/O2 /Ob2 /DNDEBUG`), Salts 2.3.0-rc.1 and SaltsUtils 4.3.0-rc.1:

| Owners | Roundtrips/s | Payload MiB/s | Batch min–max (ms) |
| --- | ---: | ---: | ---: |
| 1 | 3,930 | 0.96 | 6.41–32.39 |
| 2 | 4,133 | 1.01 | 10.21–18.00 |
| 4 | 4,229 | 1.03 | 8.45–18.48 |

This is one uncontrolled workstation run with fixed concurrency and per-Owner
session capacity 4. It establishes a reproducible workload, not a demonstrated
scaling improvement. Batch extrema and amortized time per operation are not
individual RTT percentiles. Admission throughput, TLS, saturated queues,
allocation/RSS, P95/P99 and cross-platform results still need separate workloads
and measurement before broader performance claims.

## Earlier SDK qualification

Earlier native build and packaging qualification used floating **prerelease**
ranges using `Salts.Native Version="2.3.0-*"` and
`SaltsUtils.Native Version="4.3.0-*"`. Because the NuGet feed also contains
SHA-qualified Linux-only verification snapshots (which can sort *above*
`rc.1` or `rc.2`), the CI restore dynamically selects the newest **official numeric RC tag**, or
the **stable release** when available, from GitHub Releases. It
fetches the selected official release and exact GitHub Packages NuGet V3
payloads with authenticated `curl`, compares their SHA256 digests, validates
the package archive and selects the requested SDK roots; it
**fails fast** if the requested prerelease
or target/host SDK is unavailable. It does not fall back to Salts 2.2 or
SaltsUtils 4.2. Rebuild all linked native dependencies against the same
ABI-qualified candidate; do not mix prerelease and old stable binaries.

SaltsNet currently links directly to Salts/CNet, while SaltsUtils is
resolved and validated as an explicit prerequisite for the shared 2.3/4.3
SDK qualification. Protocol-layer business logic remains in SaltsNet.

The release candidate qualification pair is [Salts 2.3.0-rc.4](https://github.com/qigao/salts/releases/tag/v2.3.0-rc.4)
and [SaltsUtils 4.3.0-rc.2](https://github.com/qigao/salts-utils/releases/tag/v4.3.0-rc.2).
Upgrade or roll back both SDKs together: Unicode is now exported only by Salts,
and SaltsUtils consumes that target. The floating restore policy above remains
unchanged; historical benchmark results retain their actual SDK versions.
macOS builds and installed SDK consumers use AppleClang, matching the rc.2
SDK's native thread-local storage ABI; GCC's emulated TLS is incompatible with
the published TinyTest runtime.
Earlier local Windows MSVC Release qualification of the rc.2 pair passed all 36 project
CTests and both installed SDK C11/C++17 consumer tests. This verifies existing
SaltsNet paths against rc.2; it does not qualify new UDP/WS protocol adapters.
The 1.1.0-rc.1 release preparation requalifies the full current graph and installed
consumers against rc.4. This includes rc.3's opt-in IDNA DNS profile and rc.4's
ManagedDial close-admission retry fix. The released 1.1.0-rc.1 still has the
legacy STUN cleanup limitation; the breaking source fix is documented below.

CNet rc.2 adds `cnet_sg_host_route_batch_with_datagrams` for routing UDP and
TCP completions through the same SG Owner, a dedicated TCP/TLS WebSocket
write/terminal bridge, and per-attempt ManagedDial admission hooks. These are
opt-in composition APIs: `cnet_manager_connect` still accepts only TCP/TLS,
while UDP uses the datagram lifecycle. SNMP transaction retries and ICE/STUN/TURN
selection, pacing and readiness remain protocol-owned. Upgrading the SDK alone
does not enable mixed SG hosting in those consumers or implement HTTP/WS
handshakes. Integration and protocol acceptance remain tracked in
[SaltsNet #50](https://github.com/qigao/salts-net/issues/50) and
[Salts #1095](https://github.com/qigao/salts/issues/1095).

The first internal ICE transport slice now separates bounded send/receive
admission and result consumption from waiting. The existing synchronous path
uses the same state; an explicit external initializer borrows the host backend.
The host exclusively observes and routes completions with the rc.2 mixed
router. Each endpoint owns one copied receive slot and at most one in-flight
send; short output buffers retain the received packet. Send results use the
admitted tag and mean local transport completion, never protocol success.
Stop closes admission and retains the endpoint, tag and callback storage until
all actual terminals have been routed. External destroy returns busy while
draining, and synchronous send/receive reject external mode before admission.

The private STUN Binding transaction now separates send settlement, response
matching and attempt deadlines from transport progress. Its Owner lends one
idle datagram exclusively, pins a copied peer, and supplies monotonic time;
each advance consumes at most one packet without observing or waiting. The
synchronous `stun_binding_request` drives the same state through owned polling.
The retry policy is preserved: `retries` counts total attempts, each with a fresh
transaction ID and a fixed timeout. This is not an implementation of RFC
exponential retransmission backoff. Invalid or late responses do not extend the
deadline, mapped output is committed only on success, and protocol timeout or
cancel does not release in-flight transport storage or receive demand. The
host must still route and stop the datagram before reuse or destruction.

The formal `ice_cnet_sg` test uses this internal adapter and transaction on
1/2/4 real SG Owners with a TCP neighbor on each backend. It covers a dropped
first response, deterministic deadline advancement, retry success and exhaustion,
late-ID/malformed response rejection, and a TCP exchange while STUN awaits a
response. It also checks copied payload ownership, bounded admission, retained
receive data, cancel before send settlement, and continued TCP/UDP progress
after one UDP endpoint stops. The synchronous regression uses real polling and
a server that drops the initial request. Pending-send timeout and deadline
overflow have separate regressions.

These private headers are not installed. Public ICE/STUN/TURN and SNMP calls
retain their synchronous mode. TURN/ICE/SNMP nonblocking protocol state,
consent/pacing, shared application hosting, public async APIs, WS composition
and installed-consumer coverage for those APIs remain open in #50. Reusing
the transaction avoids a second protocol loop or blocking a shared Owner;
rollback drains external borrowers before selecting the existing owned mode.
The existing installed SDK consumers verify unchanged public APIs, not the
private external adapter.
Local Windows MSVC Release validation of this transaction slice passed all
37 project CTests, ten consecutive runs each of `ice_cnet_sg` and `stun_cnet`,
and both independent installed SDK C11/C++17 consumer tests.

ICE server-reflexive gathering now drives the same private Binding transaction,
including response matching within one attempt and the existing cross-thread
close/wake boundary. Successful gathering transfers the actual bound socket to
the candidate; it does not replace the NAT mapping with another endpoint. One
Agent-owned unpublished socket slot covers initialization and rejected candidate
cleanup. A failed cleanup retains that slot and prevents another allocation.
Agent destruction retains failed candidate sockets (including aliases) and TURN
clients and consumes only successfully destroyed children. Checked
TURN cleanup supplies the result needed by that enclosing Owner. The legacy
void destruction APIs still cannot report incomplete cleanup to callers.

The `ice_stun_gather` CTest exercises real public gathering against a local STUN
server: a wrong ID followed by a valid response, the related bound port, close
from the candidate callback, and cross-thread close while awaiting a response.
`ice_cnet_sg` additionally verifies that an Agent retains both an unpublished
socket and aliased candidate sockets after external stop returns busy, then
releases them only after the host routes actual terminals and retries destroy.

Local Windows MSVC Release validation of this gathering/cleanup slice passed
all 38 project CTests, ten consecutive runs each of `ice_stun_gather` and
`ice_cnet_sg`, and both independent installed SDK C11/C++17 consumer tests.

### Explicit request and checked cleanup APIs (#50)

The additive API design was approved on 2026-10-10 and is implemented as follows:
`stun_request_create` allocates one opaque Owner without I/O; `start` accepts a
numeric IPv4/IPv6 address and copies all inputs during the call. It is single-use
once valid input reaches initialization, including failed initialization. The
Owner holds one bounded datagram and one Binding transaction (one send and one
copied receive slot, 548 bytes each). `progress` polls only its owned backend with
a caller-specified maximum wait, capped by the protocol deadline. `result`
distinguishes pending from a terminal protocol status and commits mapped output
only on success. All operations are non-overlapping on one thread; no public
callbacks, borrowed backend, DNS or cross-thread cancellation are added.

`stun_request_stop` cancels an unfinished transaction and drains with one total
budget, retaining the Owner on failure. A zero budget initiates stop without
waiting. `stun_request_destroy` requires successful stop, returns busy otherwise,
and clears the caller's pointer only on success. ICE/TURN checked destroy uses
the same pointer-to-pointer convention and a total cleanup budget across child
resources. Failed cleanup leaves the object closed/stopping and retryable; only
cleanup/query operations are then valid. Null owner values are idempotent; null
pointer-to-pointer arguments are invalid. No failed cleanup is silently retired.
ICE callbacks must not destroy; checked destruction rejects an active Owner.

The legacy synchronous function used a stack transport and could lose its Owner
when bounded stop failed. With the ABI break explicitly approved, the current
source removes that two-argument signature. `stun_binding_request(request,
config, mapped)` now starts and drives a fresh caller-owned `stun_request_t`
through the existing state machine. It returns the validation/start/poll/protocol
status and never stops or destroys the Owner. The caller retains the handle on
every path and explicitly checks bounded stop and destroy separately. There is
no compatibility wrapper, automatic cleanup retry or hidden retirement owner.

Migration is required: rebuild all consumers with the matching headers/library,
create a request before the synchronous call, then stop with an application
budget and destroy only after stop succeeds. Retain the handle on either cleanup
error. The synchronous call now shares start's numeric IPv4/IPv6-only contract;
resolve hostnames before calling it. Defaults, fixed per-attempt timeouts and
total-attempt retry semantics remain unchanged. `stun_discovery` accepts a
numeric address through its argument or `STUN_SERVER_HOST` and reports protocol
and cleanup errors separately. The published 1.1.0-rc.1 package is unchanged.

Choosing explicit ownership avoids duplicating the asynchronous protocol loop
and makes bounded cleanup failure observable without losing callback storage.
Keeping the old signature could not return that cleanup obligation; unbounded
drain or a process-global retirement queue would change latency or ownership.
Rollback requires draining all live Owners and replacing headers and libraries
together with consumers rebuilt for the previous signature. Email/LDAP/SNMP/
TURN/ICE void destruction still cannot report whether the object was released;
use ICE/TURN checked destroy. Email/LDAP/SNMP checked cleanup remains open.
No generic protocol Manager is introduced.

`stun_cnet` tests synchronous success/retry and exact protocol timeout, unchanged
failure output, deterministic destroy rejection before stop, retained handle and
stable protocol result through cleanup. `stun_request` tests additionally cover
copied inputs, response matching/retry, timeout, cancellation, zero-budget stop,
retained destroy rejection and invalid/unstarted cleanup. `ice_cnet_sg` verifies
checked destroy retains shared child aliases until real external terminals;
gathering tests also reject checked destruction from a callback. Allocation and
backend initialization fault injection remains a follow-up validation gap.
The independent installed C11/C++17 consumers now execute a real loopback STUN
request/response using only public installed APIs, execute the changed synchronous
ABI with protocol timeout and retained cleanup ownership, then exercise ICE/TURN
checked cleanup. They do not qualify public mixed-protocol hosting or performance.
DNS remains a separate open boundary: synchronous UDP `getaddrinfo` currently
precedes the transaction deadline and cannot be woken by the ICE close target.

Local Windows MSVC Release: all 39 source CTests and both installed consumers
passed after adding the public API and runtime exchange coverage.

The breaking synchronous ownership fix passed local Windows MSVC Release:
the nine ICE/STUN/TURN CTests, all 39 source CTests, and both installed C11/C++17
consumers. The same build also compiled the examples, including `stun_discovery`.

## Build with Slate

Use [Slate 0.1.21](https://github.com/qigao/slates-build/releases/tag/v0.1.21)
and Ninja 1.10 or newer. Keep Slate's `bin/` and `share/slates/` directories
under the same prefix and put `bin/` on `PATH`. Copy
[.env.example](.env.example) to `.env` and set the paths to the SDKs and the
generator payloads. Slate reads declared variables from `.env`. Values
exported by the parent process take precedence.

```sh
slate doctor --preset tests
slate build --preset tests
slate test --preset tests --list
slate test --preset tests
slate exec install-sdk -- --preset release --prefix out/saltsnet-sdk
```

| Configuration | Slate selection |
| --- | --- |
| Windows x64 or ARM64 LLVM-MinGW | `--preset tests --compiler llvm-mingw` |
| Windows x64 MSVC with matching SDKs | `--preset msvc-tests --compiler msvc` with `VSDEVCMD_BAT` |
| Linux x64 or ARM64 | `--preset tests --compiler clang` |
| macOS ARM64 | `--preset tests --compiler clang` with `llvm-ar` on `PATH` |
| Android ARM64 or x64, API 26 | `--preset android-release --platform android-arm64` or `--platform android-x64` |

Use `release` or `msvc-release` for a build with examples and without test
targets, `debug-tests` for debug tests, and `linux-asan-ubsan` or `linux-tsan`
for Linux Clang sanitizer builds. The LDAP integration executable is built with
the tests and can be run explicitly against a configured server with
`slate run --preset tests --target test_ldap_integration`.

For Android, set `ANDROID_NDK_LLVM_ROOT` to the NDK's prebuilt LLVM directory
for the machine running Slate. Use the matching Android SDK roots. [CI](.github/workflows/native-sdk-release.yml) checks ELF LOAD
alignment in both installed Android SDKs. Running target tests requires an
Android device or emulator.

### Upstream dependency versions

[.env.example](.env.example) selects SaltsBase 0.1.17,
CMeta 0.1.19, SaltsUtils 0.1.20 and the published SaltsCNet 0.1.32 SDK.
Use the SaltsBase 0.1.17 archives from producer run
[49800663010](https://github.com/qigao/salts-base/actions/runs/49800663010).
Earlier archives with the same version have different digests. Restore into
a fresh directory and check the Base digest against CMeta and SaltsUtils.
Use the SDKs built for the selected platform and compiler. The CI restore
checks the CNet release archive against the [release lock](slates/ci/cnet-release-lock.json),
the SDK provenance and the successful producer run. CNet records the source
commit of its own cache tooling. SaltsNet uses the
[vcpkg-cache master](https://github.com/qigao/vcpkg-cache/tree/master)
checkout for compiler and generator setup. All SDK profiles must record the
same infrastructure checkout. The build consumes the published SDKs directly
and requires no separate port installation. Set `SALTS_CNET_ROOT` to the
restored SDK prefix. The published Windows SDK profiles use LLVM-MinGW.

Set `SALTSNET_RE2C_ROOT` and `LEMON_ROOT` from the vcpkg-cache receipts for
`Qigao.Re2c.Binary` and `Qigao.Lemon.Binary`. Both executables run on the
build host. Lemon also reads `share/lemon/lempar.c` from its payload. If the
compiler, target SDK or triplet changes, use a new build directory and
validate with the full Slate build and test graph.

For a local Lemon restore, use the checked-out vcpkg-cache release and the
same [Lemon lock](slates/lemon.lock.json) as CI. On Windows x64, run the
following with GitHub Packages read access.

```powershell
python "$env:VCPKG_CACHE_REPOSITORY_ROOT/scripts/restore-native-dependency.py" locked `
  slates/lemon.lock.json --destination build/upstream/lemon-windows-x64-1.0.0 `
  --payload tools/windows-x64 --require share/lemon/lempar.c `
  --require share/lemon/source.json --executable bin/lemon.exe
```

### Check the installed SDK

The existing C11 and C++17 SDK tests run through the root Slate project.
Set `SALTSNET_ROOT` to the installed prefix before running them.

```sh
slate test --preset sdk-tests --targets installed_saltsnet_c11 installed_saltsnet_cpp17
```

Use `msvc-sdk-tests` for an MSVC SDK. Use the same platform and compiler as
the install. The test targets load the stage's package manifests and run
against the staged shared libraries.

## Use the installed SDK

The installation contains `share/slate/<target>/pkg.json` and
`lib/pkgconfig/<target>.pc` files. Keep the install tree together when moving
it. SaltsNet libraries use the target names in the [module table](#modules).
Import each required upstream package at the version recorded in the
SaltsNet package's `dependencyVersions`. Slate stages the shared runtime from
its producer package. Applications upgrading from SaltsNetUtils 0.1.7 should
switch the SaltsNet and upstream SDK prefixes together and regenerate the
build graph. To roll back, restore the previous set of SDK prefixes.

Add the installed package manifests to `libraries` in your project's `slate.json`.

```json
{
  "env": ["SALTSNET_ROOT"],
  "libraries": [
    "${envPath:SALTSNET_ROOT}/share/slate/SaltsTCPProxy/pkg.json",
    "${envPath:SALTSNET_ROOT}/share/slate/SaltsSNMP/pkg.json"
  ]
}
```

Add `SaltsTCPProxy` and `SaltsSNMP` to the consumer target's `private.deps`
or `public.deps` as appropriate. A consumer that calls CNet directly can also
import `share/slate/salts_cnet/pkg.json`.

### Migration from the CMake SDK

The module manifests now drive builds, tests and releases from one graph.
The SDK uses Slate and pkg-config metadata in place of the old
`SaltsNet::` CMake package. Windows DLL basenames and Android library names
follow the previous SDK. Linux and macOS consumers should relink against the
Slate SDK's shared library names. To roll back the build, use the previous
SaltsNet revision together with the SDK versions pinned in that revision.

## Migration from TurboNet / CoroNet

The repository no longer provides CoroNet or `TurboNet::*` compatibility aliases.

Migration rules:

- replace `TurboNet::*` link targets with the corresponding Slate targets from the module table;
- move CoroNet socket/context/coroutine use to Salts CNet's explicit client/listener/session handles and `cnet_poll()`;
- keep one runtime owner;
- preserve CNet's bounded admission, cancellation, drain, and shutdown semantics;
- use CMeta for protocol enums and type descriptions;
- introduce CFlow only at call sites that actually require graph-style orchestration.

There is no silent fallback to the old naming or runtime model. Residual legacy references should fail during configuration or compilation.

## Design rules

- Build on Salts primitives instead of wrapping them in another opaque runtime.
- Keep networking ownership and shutdown explicit.
- Keep protocol tooling separate from product/session/control-plane semantics.
- Preserve bounded request state and deterministic failure behavior.
- Reuse CMeta semantics across protocol boundaries.
- Keep dependency direction one-way: `SaltsNet -> Salts`.

---

**Salts provides the network/runtime semantics. SaltsNet turns them into reusable protocol tools.**


The [0.1.0 release notes](docs/releases/0.1.0.md) describe the previous SDK.
The [native SDK workflow](.github/workflows/native-sdk-release.yml) stages
archives for all seven release profiles. Each `saltsnet-sdk-manifest.json`
records the profile, source revision and pinned inputs. Pushes to `master`
qualify and assemble the SDKs. For a new release, set the version in
`slate.json` and explicitly dispatch the workflow on `master` with
`publish_release=true`. The publish job verifies the archive checksums
and publishes the exact qualified source at that version's tag.
