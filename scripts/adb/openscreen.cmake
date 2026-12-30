# 对应 platform-tools-34.0.4 的 external/openscreen/Android.bp 和
# third_party/abseil/Android.bp。仅取 DNS-SD 发现及其平台依赖。
set(osp_sources
    discovery/dnssd/impl/conversion_layer.cc
    discovery/dnssd/impl/dns_data_graph.cc
    discovery/dnssd/impl/instance_key.cc
    discovery/dnssd/impl/network_interface_config.cc
    discovery/dnssd/impl/publisher_impl.cc
    discovery/dnssd/impl/querier_impl.cc
    discovery/dnssd/impl/service_dispatcher.cc
    discovery/dnssd/impl/service_instance.cc
    discovery/dnssd/impl/service_key.cc
    discovery/dnssd/public/dns_sd_instance.cc
    discovery/dnssd/public/dns_sd_instance_endpoint.cc
    discovery/dnssd/public/dns_sd_txt_record.cc
    discovery/mdns/mdns_probe.cc
    discovery/mdns/mdns_probe_manager.cc
    discovery/mdns/mdns_publisher.cc
    discovery/mdns/mdns_querier.cc
    discovery/mdns/mdns_reader.cc
    discovery/mdns/mdns_receiver.cc
    discovery/mdns/mdns_records.cc
    discovery/mdns/mdns_responder.cc
    discovery/mdns/mdns_sender.cc
    discovery/mdns/mdns_service_impl.cc
    discovery/mdns/mdns_trackers.cc
    discovery/mdns/mdns_writer.cc
    discovery/mdns/public/mdns_service.cc
    platform/base/error.cc
    platform/base/interface_info.cc
    platform/base/ip_address.cc
    platform/base/udp_packet.cc
    platform/api/udp_socket.cc
    util/alarm.cc
    util/big_endian.cc
    platform/impl/network_interface.cc
    platform/impl/time.cc
    third_party/abseil/src/absl/base/internal/raw_logging.cc
    third_party/abseil/src/absl/base/internal/throw_delegate.cc
    third_party/abseil/src/absl/hash/internal/city.cc
    third_party/abseil/src/absl/hash/internal/hash.cc
    third_party/abseil/src/absl/numeric/int128.cc
    third_party/abseil/src/absl/strings/ascii.cc
    third_party/abseil/src/absl/strings/charconv.cc
    third_party/abseil/src/absl/strings/escaping.cc
    third_party/abseil/src/absl/strings/internal/charconv_bigint.cc
    third_party/abseil/src/absl/strings/internal/charconv_parse.cc
    third_party/abseil/src/absl/strings/internal/escaping.cc
    third_party/abseil/src/absl/strings/internal/memutil.cc
    third_party/abseil/src/absl/strings/internal/utf8.cc
    third_party/abseil/src/absl/strings/match.cc
    third_party/abseil/src/absl/strings/numbers.cc
    third_party/abseil/src/absl/strings/str_cat.cc
    third_party/abseil/src/absl/strings/str_replace.cc
    third_party/abseil/src/absl/strings/str_split.cc
    third_party/abseil/src/absl/strings/string_view.cc
    third_party/abseil/src/absl/strings/substitute.cc
    third_party/abseil/src/absl/types/bad_optional_access.cc
    third_party/abseil/src/absl/types/bad_variant_access.cc
)
if(WIN32)
    list(APPEND osp_sources platform/impl/network_interface_win.cc)
elseif(APPLE)
    list(APPEND osp_sources platform/impl/network_interface_mac.cc)
else()
    list(APPEND osp_sources platform/impl/network_interface_linux.cc)
endif()
list(TRANSFORM osp_sources PREPEND "${OPENSCREEN}/")

# 将 OpenScreen 和 ADB 的事件循环适配器放入同一归档，避免静态库循环依赖。
add_library(openscreen OBJECT ${osp_sources})
set_target_properties(openscreen PROPERTIES CXX_STANDARD 17)
target_include_directories(openscreen PUBLIC
    ${OPENSCREEN}
    ${OPENSCREEN}/third_party/abseil/src)
target_compile_options(openscreen PRIVATE -fno-strict-aliasing)
target_link_libraries(libadb PRIVATE openscreen)
if(APPLE)
    target_compile_definitions(openscreen PRIVATE __APPLE_USE_RFC_3542)
    target_compile_definitions(libadb PRIVATE __APPLE_USE_RFC_3542)
    # macOS 提供系统 DNS-SD，沿用 34.0.4 的 Bonjour 默认后端和 OpenScreen 选项。
    target_sources(libadb PRIVATE ${V}/adb/client/mdnsresponder_client.cpp)
else()
    target_compile_definitions(libadb PRIVATE ADB_OPENSCREEN_ONLY=1)
endif()

target_sources(libadb PRIVATE
    ${V}/adb/adb_mdns.cpp
    ${V}/adb/client/mdns_utils.cpp
    ${V}/adb/client/transport_mdns.cpp
    ${V}/adb/client/openscreen/mdns_service_info.cpp
    ${V}/adb/client/openscreen/mdns_service_watcher.cpp
    ${V}/adb/client/openscreen/platform/logging.cpp
    ${V}/adb/client/openscreen/platform/task_runner.cpp
    ${V}/adb/client/openscreen/platform/udp_socket.cpp)
