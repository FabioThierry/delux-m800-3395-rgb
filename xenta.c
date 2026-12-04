#define _GNU_SOURCE
#include "xenta.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/hidraw.h>
#include <linux/input.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/file.h>
#include <time.h>
#include <unistd.h>

#define XENTA_VID 0x1d57
#define M800_RGB_PID 0xfa7d
#define XENTA_PID_RECEIVER 0xfa60
#define M800_RGB_MODEL 0x3a
#define XENTA_PID_FA26 0xfa26
#define XENTA_PID_2250 0x2250
#define XENTA_PID_FA73 0xfa73
#define XENTA_PID_FA77 0xfa77
#define XENTA_PID_FA75 0xfa75
#define BATTERY_TIMEOUT_MS 3000
#define ACK_TIMEOUT_MS 3000
#define MACRO_REPORT_ID 0x09
#define MACRO_REPORT_SIZE 64
#define MACRO_EVENT_LIMIT 50
#define MACRO_DELAY_LIMIT_MS 120

void usage(void);

static int
is_m800_rgb(uint16_t pid) {
    return pid == M800_RGB_PID || pid == XENTA_PID_RECEIVER;
}

static int
matches_pid(uint16_t pid, int rgb_only) {
    return is_m800_rgb(pid) || (!rgb_only &&
        (pid == XENTA_PID_FA26 || pid == XENTA_PID_2250 ||
         pid == XENTA_PID_FA73 || pid == XENTA_PID_FA77 || pid == XENTA_PID_FA75));
}

static int64_t
now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static int
receiver_has_m800(int fd) {
    const int64_t deadline = now_ms() + 3200;
    struct pollfd pfd = {.fd = fd, .events = POLLIN};
    while(now_ms() < deadline) {
        if(poll(&pfd, 1, 100) <= 0) continue;
        if(!(pfd.revents & POLLIN)) return 0;
        uint8_t report[64];
        ssize_t length = read(fd, report, sizeof(report));
        if(length >= 5 && report[0] == 0x03 && report[1] == M800_RGB_MODEL) return 1;
    }
    return 0;
}

static int
hidraw_open_config(int rgb_only, uint16_t *pid) {
    DIR *dir = opendir("/dev");
    int result = -1;
    if(dir == NULL) {
        return -1;
    }
    struct dirent *entry;
    while((entry = readdir(dir)) != NULL) {
        if(strncmp(entry->d_name, "hidraw", 6) != 0) {
            continue;
        }
        char path[320];
        snprintf(path, sizeof(path), "/dev/%s", entry->d_name);
        int fd = open(path, O_RDWR | O_CLOEXEC);
        if(fd < 0) {
            continue;
        }
        struct hidraw_devinfo info;
        struct hidraw_report_descriptor desc = {0};
        if(ioctl(fd, HIDIOCGRAWINFO, &info) == 0 &&
           info.bustype == BUS_USB &&
           (uint16_t)info.vendor == XENTA_VID &&
           matches_pid((uint16_t)info.product, rgb_only)) {
            int desc_size;
            if(ioctl(fd, HIDIOCGRDESCSIZE, &desc_size) == 0 &&
               desc_size > 0 && (size_t)desc_size <= sizeof(desc.value)) {
                desc.size = (unsigned int)desc_size;
                const uint8_t feature_collection[] = {0x05, 0x0b, 0x09, 0x00, 0xa1, 0x01};
                if(ioctl(fd, HIDIOCGRDESC, &desc) == 0 &&
                   memmem(desc.value, desc.size, feature_collection, sizeof(feature_collection))) {
                    if(result >= 0 && (uint16_t)info.product != M800_RGB_PID) {
                        close(fd);
                        continue;
                    }
                    if(result >= 0) close(result);
                    result = fd;
                    *pid = (uint16_t)info.product;
                    if(*pid == M800_RGB_PID) {
                        break;
                    }
                    continue;
                }
            }
        }
        close(fd);
    }
    closedir(dir);
    return result;
}

static int
set_feature(int fd, const uint8_t *buf, size_t len) {
    return ioctl(fd, HIDIOCSFEATURE(len), (void *)buf) < 0 ? -1 : 0;
}

static int
get_feature(int fd, uint8_t *buf, size_t len) {
    return ioctl(fd, HIDIOCGFEATURE(len), buf);
}

static int
valid_receiver_payload(const uint8_t *buf, int count, int offset) {
    if(buf[0] == 0x06) {
        return count >= offset + 2 && (buf[offset] ^ buf[offset + 1]) == 0xff;
    }
    int payload_length = buf[0] == 0x04 ? 47 : buf[0] == 0x05 ? 8 : 54;
    int checksum = offset + payload_length;
    if(count < checksum + 2) return 0;
    unsigned int sum = 0;
    for(int i = offset; i < checksum; i++) sum += buf[i];
    return sum == ((unsigned int)buf[checksum] << 8 | buf[checksum + 1]);
}

static int
read_config(int fd, uint8_t id, size_t len, uint8_t *out) {
    uint8_t handshake[8] = {0xa0, id, (uint8_t)len, 0, 0, 0, 0, 0};
    struct hidraw_devinfo info;
    int receiver = ioctl(fd, HIDIOCGRAWINFO, &info) == 0 &&
                   (uint16_t)info.product == XENTA_PID_RECEIVER;
    uint8_t ready[8] = {0};
    int count = 0;
    for(int attempt = 0; attempt < 3; attempt++) {
        handshake[4] = receiver && attempt < 2;
        if(set_feature(fd, handshake, sizeof(handshake)) < 0) {
            fprintf(stderr, "Falha no pedido HID %#04x: %s\n", id, strerror(errno));
            return -1;
        }
        usleep(600000);
        ready[0] = 0xa0;
        count = get_feature(fd, ready, sizeof(ready));
        if(count < 0 || (count >= 2 && ready[1] == 1)) break;
    }
    if(count < 2 || ready[1] != 1) {
        fprintf(stderr, "Sem confirmacao do pedido HID %#04x (%d bytes, estado %#04x)\n",
                id, count, ready[1]);
        return -1;
    }
    memset(out, 0, len);
    out[0] = id;
    const size_t payload_end = id == 0x04 ? 49 : id == 0x05 ? 10 : id == 0x06 ? 3 : 56;
    count = get_feature(fd, out, len);
    if(receiver && count >= 3 && out[0] == id && out[1] == len + 2) {
        /* The receiver can return the payload with or without a status byte. */
        if(valid_receiver_payload(out, count, 2)) {
            out[1] = (uint8_t)len;
        } else if(valid_receiver_payload(out, count, 3)) {
            memmove(out + 2, out + 3, (size_t)count - 3);
            out[count - 1] = 0;
            out[1] = (uint8_t)len;
            count--;
        }
    }
    if(count < (int)payload_end || out[0] != id || out[1] != len) {
        fprintf(stderr, "Resposta HID %#04x invalida (%d bytes, cabecalho %02x %02x %02x)\n",
                id, count, out[0], out[1], out[2]);
        return -1;
    }
    return 0;
}

static int
wait_ack(int fd, uint8_t report_id, int timeout_ms) {
    struct pollfd pfd;
    pfd.fd = fd;
    pfd.events = POLLIN;
    int64_t deadline = now_ms() + timeout_ms;
    while(now_ms() < deadline) {
        int ready = poll(&pfd, 1, 100);
        if(ready <= 0) {
            continue;
        }
        uint8_t buf[64];
        ssize_t n = read(fd, buf, sizeof(buf));
        if(n < 5) {
            continue;
        }
        if(buf[0] == 0x03 && buf[2] == 0x50 && buf[3] == 0 && buf[4] == report_id) {
            return 0;
        }
    }
    return -1;
}

static int
write_config(int fd, const uint8_t *buf, size_t len) {
    uint8_t drain[64];
    struct pollfd pfd;
    pfd.fd = fd;
    pfd.events = POLLIN;
    while(poll(&pfd, 1, 0) > 0) {
        if(read(fd, drain, sizeof(drain)) <= 0) {
            break;
        }
    }
    for(int attempt = 0; attempt < 3; attempt++) {
        if(set_feature(fd, buf, len) < 0) {
            return -1;
        }
        if(wait_ack(fd, buf[0], ACK_TIMEOUT_MS) == 0) {
            return 0;
        }
        usleep(200000);
    }
    return -1;
}

static void
set_checksum(uint8_t *buf, int start, int end, int pos) {
    unsigned int sum = 0;
    for(int i = start; i <= end; i++) {
        sum += buf[i];
    }
    buf[pos] = (sum >> 8) & 0xff;
    buf[pos + 1] = sum & 0xff;
}

static void
write_buf_from_read(const uint8_t *read_buf, uint8_t *write_buf, size_t len) {
    write_buf[0] = read_buf[0];
    write_buf[1] = read_buf[1];
    write_buf[2] = 0x01;
    for(size_t i = 2; i + 1 < len; i++) {
        write_buf[i + 1] = read_buf[i];
    }
}

static int
parse_hex_color_x(const char *str, uint32_t *out) {
    if(strlen(str) != 6) {
        return -1;
    }
    uint32_t color = 0;
    for(int i = 0; i < 6; i++) {
        char c = str[i];
        int value;
        if(c >= '0' && c <= '9') {
            value = c - '0';
        } else if(c >= 'a' && c <= 'f') {
            value = c - 'a' + 10;
        } else if(c >= 'A' && c <= 'F') {
            value = c - 'A' + 10;
        } else {
            return -1;
        }
        color = (color << 4) | (uint32_t)value;
    }
    *out = color;
    return 0;
}

static int
cmd_charge(int fd) {
    struct pollfd pfd;
    pfd.fd = fd;
    pfd.events = POLLIN;
    int64_t deadline = now_ms() + BATTERY_TIMEOUT_MS;
    while(now_ms() < deadline) {
        if(poll(&pfd, 1, 100) <= 0) {
            continue;
        }
        uint8_t buf[32];
        ssize_t n = read(fd, buf, sizeof(buf));
        if(n < 5 || buf[0] != 0x03 || buf[2] != 0x40) {
            continue;
        }
        if(buf[3] == 3) {
            printf("charging\n");
        } else if(buf[3] == 2) {
            printf("100%%\n");
        } else {
            printf("%u%%\n", buf[4]);
        }
        return 0;
    }
    fprintf(stderr, "Nao foi possivel ler a bateria\n");
    return -1;
}

static int
parse_int(const char *arg, int min, int max, int *value) {
    char *end;
    errno = 0;
    long parsed = strtol(arg, &end, 10);
    if(errno != 0 || end == arg || *end != '\0' || parsed < min || parsed > max) {
        return -1;
    }
    *value = (int)parsed;
    return 0;
}

static int
cmd_set_poll(int fd, int argc, char **argv) {
    if(argc < 1) {
        usage();
        return -1;
    }
    int hz;
    if(parse_int(argv[0], 125, 1000, &hz) < 0) {
        fprintf(stderr, "Taxa nao suportada (125/250/500/1000)\n");
        return -1;
    }
    int index;
    if(hz == 125) {
        index = 0;
    } else if(hz == 250) {
        index = 1;
    } else if(hz == 500) {
        index = 2;
    } else if(hz == 1000) {
        index = 3;
    } else {
        fprintf(stderr, "Taxa nao suportada (125/250/500/1000)\n");
        return -1;
    }
    uint8_t read_buf[9];
    if(read_config(fd, 0x06, sizeof(read_buf), read_buf) < 0) {
        fprintf(stderr, "Falha ao ler polling rate\n");
        return -1;
    }
    uint8_t rate = (uint8_t)((read_buf[2] & 0xf0) | (index + 1));
    uint8_t write_buf[9] = {0x06, 0x09, 0x01, rate, (uint8_t)~rate, 0, 0, 0, 0};
    return write_config(fd, write_buf, sizeof(write_buf));
}

static int
cmd_set_dpi(int fd, int argc, char **argv) {
    if(argc < 5 || argc > 8) {
        fprintf(stderr, "Esperados de 5 a 8 valores de DPI\n");
        return -1;
    }
    int dpi[8];
    for(int i = 0; i < argc; i++) {
        if(parse_int(argv[i], 0, 26000, &dpi[i]) < 0 || dpi[i] % 50 != 0) {
            fprintf(stderr, "DPI deve ser 0 ou multiplo de 50 ate 26000\n");
            return -1;
        }
    }
    uint8_t read_buf[56];
    uint8_t write_buf[56];
    if(read_config(fd, 0x04, sizeof(read_buf), read_buf) < 0) {
        fprintf(stderr, "Falha ao ler configuracao de DPI\n");
        return -1;
    }
    write_buf_from_read(read_buf, write_buf, sizeof(read_buf));
    for(int i = 0; i < argc; i++) {
        if(dpi[i] > 0) {
            unsigned int code = (unsigned int)(dpi[i] / 50 - 1);
            write_buf[8 + i] = code & 0xff;
            write_buf[16 + i] = (code >> 8) & 0xff;
            write_buf[5] |= (uint8_t)(1 << i);
        } else {
            write_buf[5] &= (uint8_t)~(1 << i);
        }
    }
    if(write_buf[5] == 0) {
        fprintf(stderr, "Mantenha pelo menos um nivel de DPI ativo\n");
        return -1;
    }
    int active = write_buf[24];
    if(active < 1 || active > 8 || !(write_buf[5] & (1 << (active - 1)))) {
        write_buf[24] = (uint8_t)__builtin_ffs(write_buf[5]);
    }
    set_checksum(write_buf, 3, 49, 50);
    return write_config(fd, write_buf, sizeof(write_buf));
}

static int
cmd_set_colors(int fd, int argc, char **argv) {
    if(argc < 5 || argc > 8) {
        fprintf(stderr, "Esperadas de 5 a 8 cores\n");
        return -1;
    }
    uint32_t colors[8];
    for(int i = 0; i < argc; i++) {
        if(parse_hex_color_x(argv[i], &colors[i]) < 0) {
            fprintf(stderr, "Cor invalida: %s\n", argv[i]);
            return -1;
        }
    }
    uint8_t read_buf[56];
    uint8_t write_buf[56];
    if(read_config(fd, 0x04, sizeof(read_buf), read_buf) < 0) {
        fprintf(stderr, "Falha ao ler configuracao de cores\n");
        return -1;
    }
    write_buf_from_read(read_buf, write_buf, sizeof(read_buf));
    for(int i = 0; i < argc; i++) {
        write_buf[25 + i * 3] = (colors[i] >> 16) & 0xff;
        write_buf[26 + i * 3] = (colors[i] >> 8) & 0xff;
        write_buf[27 + i * 3] = colors[i] & 0xff;
    }
    set_checksum(write_buf, 3, 49, 50);
    return write_config(fd, write_buf, sizeof(write_buf));
}

static int
cmd_set_lod(int fd, int argc, char **argv) {
    if(argc < 1) {
        usage();
        return -1;
    }
    int lod;
    if(parse_int(argv[0], 1, 2, &lod) < 0) {
        fprintf(stderr, "LOD deve ser 1 ou 2\n");
        return -1;
    }
    uint8_t read_buf[56];
    uint8_t write_buf[56];
    if(read_config(fd, 0x04, sizeof(read_buf), read_buf) < 0) {
        return -1;
    }
    write_buf_from_read(read_buf, write_buf, sizeof(read_buf));
    write_buf[3] = (uint8_t)(((lod - 1) << 4) | (write_buf[3] & 0x0f));
    set_checksum(write_buf, 3, 49, 50);
    return write_config(fd, write_buf, sizeof(write_buf));
}

static int
cmd_set_debounce(int fd, int argc, char **argv) {
    if(argc < 1) {
        usage();
        return -1;
    }
    int value;
    if(parse_int(argv[0], 0, 50, &value) < 0) {
        fprintf(stderr, "Debounce deve ser 0-50\n");
        return -1;
    }
    uint8_t read_buf[15];
    uint8_t write_buf[15];
    if(read_config(fd, 0x05, sizeof(read_buf), read_buf) < 0) {
        return -1;
    }
    write_buf_from_read(read_buf, write_buf, sizeof(read_buf));
    write_buf[10] = (uint8_t)value;
    set_checksum(write_buf, 3, 10, 11);
    return write_config(fd, write_buf, sizeof(write_buf));
}

static int
cmd_set_powerdown(int fd, int argc, char **argv, uint16_t pid) {
    if(argc < 1) {
        usage();
        return -1;
    }
    int value;
    int min = is_m800_rgb(pid) ? 1 : 3;
    int max = is_m800_rgb(pid) ? 60 : 10;
    if(parse_int(argv[0], min, max, &value) < 0) {
        fprintf(stderr, "Tempo de sono deve ser %d-%d minutos\n", min, max);
        return -1;
    }
    uint8_t read_buf[15];
    uint8_t write_buf[15];
    if(read_config(fd, 0x05, sizeof(read_buf), read_buf) < 0) {
        return -1;
    }
    write_buf_from_read(read_buf, write_buf, sizeof(read_buf));
    /* The sleep timer shares the upper nibbles of the speed and brightness bytes. */
    write_buf[4] = (uint8_t)((write_buf[4] & 0x0f) | (value & 0xf0));
    write_buf[5] = (uint8_t)((write_buf[5] & 0x0f) | ((value & 0x0f) << 4));
    set_checksum(write_buf, 3, 10, 11);
    return write_config(fd, write_buf, sizeof(write_buf));
}

static int
cmd_set_light_timeout(int fd, int argc, char **argv) {
    int minutes;
    if(argc != 1 || parse_int(argv[0], 1, 60, &minutes) < 0) {
        fprintf(stderr, "Tempo para apagar o RGB deve ser 1-60 minutos\n");
        return -1;
    }
    uint8_t read_buf[15];
    uint8_t write_buf[15];
    if(read_config(fd, 0x05, sizeof(read_buf), read_buf) < 0) return -1;
    write_buf_from_read(read_buf, write_buf, sizeof(read_buf));
    write_buf[9] = (uint8_t)minutes;
    set_checksum(write_buf, 3, 10, 11);
    return write_config(fd, write_buf, sizeof(write_buf));
}

static int
cmd_set_light(int fd, int argc, char **argv) {
    if(argc < 1) {
        fprintf(stderr, "Uso: set light <mode 0-11> [brightness 1-8] [speed 4-8] [RRGGBB]\n");
        return -1;
    }
    int mode;
    if(parse_int(argv[0], 0, 11, &mode) < 0) {
        fprintf(stderr, "Modo de luz invalido (0-11)\n");
        return -1;
    }
    int brightness, speed;
    uint32_t color = 0;
    int set_brightness = argc >= 2 && strcmp(argv[1], "-") != 0;
    int set_speed = argc >= 3 && strcmp(argv[2], "-") != 0;
    int set_color = argc >= 4 && strcmp(argv[3], "-") != 0;
    if((set_brightness && parse_int(argv[1], 1, 8, &brightness) < 0) ||
       (set_speed && parse_int(argv[2], 4, 8, &speed) < 0) || argc > 4) {
        fprintf(stderr, "Brilho deve ser 1-8 e velocidade 4-8\n");
        return -1;
    }
    if(set_color) {
        if(parse_hex_color_x(argv[3], &color) < 0) {
            fprintf(stderr, "Cor invalida (use formato hex RRGGBB): %s\n", argv[3]);
            return -1;
        }
    }
    uint8_t read_buf[15];
    uint8_t write_buf[15];
    if(read_config(fd, 0x05, sizeof(read_buf), read_buf) < 0) {
        fprintf(stderr, "Falha ao ler Report 0x05\n");
        return -1;
    }
    write_buf_from_read(read_buf, write_buf, sizeof(read_buf));
    write_buf[3] = (uint8_t)((write_buf[3] & 0x0f) | (mode << 4));
    if(set_brightness) write_buf[5] = (uint8_t)((write_buf[5] & 0xf0) | brightness);
    if(set_speed) write_buf[4] = (uint8_t)((write_buf[4] & 0xf0) | (9 - speed));
    if(set_color) {
        write_buf[6] = (uint8_t)(color >> 16);
        write_buf[7] = (uint8_t)(color >> 8);
        write_buf[8] = (uint8_t)color;
    }
    set_checksum(write_buf, 3, 10, 11);
    return write_config(fd, write_buf, sizeof(write_buf));
}

static int
cmd_get_config(int fd, uint16_t pid) {
    uint8_t r4[56];
    uint8_t r5[15];
    uint8_t r6[9] = {0};
    int poll_read;
    if(pid == XENTA_PID_RECEIVER) {
        poll_read = read_config(fd, 0x06, sizeof(r6), r6) == 0;
        usleep(250000);
        if(read_config(fd, 0x05, sizeof(r5), r5) < 0) {
            fprintf(stderr, "Falha ao ler Report 0x05\n");
            return -1;
        }
        usleep(250000);
    }
    if(read_config(fd, 0x04, sizeof(r4), r4) < 0) {
        fprintf(stderr, "Falha ao ler Report 0x04\n");
        return -1;
    }
    if(pid != XENTA_PID_RECEIVER) {
        usleep(100000);
        if(read_config(fd, 0x05, sizeof(r5), r5) < 0) {
            fprintf(stderr, "Falha ao ler Report 0x05\n");
            return -1;
        }
        usleep(100000);
        if(read_config(fd, 0x06, sizeof(r6), r6) < 0) {
            fprintf(stderr, "Falha ao ler Report 0x06\n");
            return -1;
        }
        poll_read = 1;
    }

    int poll_idx = poll_read ? (r6[2] & 0x0f) - 1 : -1;
    int poll_rates[] = {125, 250, 500, 1000};
    int poll = (poll_idx >= 0 && poll_idx < 4) ? poll_rates[poll_idx] : 0;

    int lod = (r4[2] & 0x10) ? 2 : 1;
    int motion = (r4[is_m800_rgb(pid) ? 6 : 3] & 0x01) != 0;

    int dpis[8];
    char dpi_colors[8][7];
    for(int i = 0; i < 8; i++) {
        unsigned int code = (unsigned int)r4[7 + i] | ((unsigned int)r4[15 + i] << 8);
        dpis[i] = (r4[4] & (1 << i)) ? (int)(code + 1) * 50 : 0;
        snprintf(dpi_colors[i], sizeof(dpi_colors[i]), "%02x%02x%02x",
                 r4[24 + i * 3], r4[25 + i * 3], r4[26 + i * 3]);
    }

    int light_mode = (r5[2] >> 4) & 0x0f;
    int speed = 9 - (r5[3] & 0x0f);
    int brightness = r5[4] & 0x0f;
    char light_color[7];
    snprintf(light_color, sizeof(light_color), "%02x%02x%02x", r5[5], r5[6], r5[7]);

    int sleep = (r5[3] & 0xf0) | (r5[4] >> 4);
    int debounce = r5[9];

    printf("{\n");
    printf("  \"usb_id\": \"1d57:%04x\",\n", pid);
    printf("  \"poll\": %d,\n", poll);
    printf("  \"lod\": %d,\n", lod);
    printf("  \"motion_wakeup\": %s,\n", motion ? "true" : "false");
    printf("  \"ripple_control\": %s,\n", (r4[3] & 1) ? "true" : "false");
    printf("  \"angle_snap\": %s,\n", (r4[5] & 1) ? "true" : "false");
    printf("  \"debounce\": %d,\n", debounce);
    printf("  \"powerdown\": %d,\n", sleep);
    printf("  \"light_timeout\": %u,\n", r5[8]);
    printf("  \"active_dpi_stage\": %u,\n", r4[23]);
    printf("  \"dpis\": [");
    for(int i = 0; i < 8; i++) printf("%s%d", i ? ", " : "", dpis[i]);
    printf("],\n  \"dpi_colors\": [");
    for(int i = 0; i < 8; i++) printf("%s\"%s\"", i ? ", " : "", dpi_colors[i]);
    printf("],\n");
    printf("  \"light_mode\": %d,\n", light_mode);
    printf("  \"brightness\": %d,\n", brightness);
    printf("  \"speed\": %d,\n", speed);
    printf("  \"light_color\": \"%s\"\n", light_color);
    printf("}\n");
    return 0;
}

static int
cmd_set_sensor_flag(int fd, int argc, char **argv, size_t offset, uint8_t mask) {
    if(argc != 1) {
        usage();
        return -1;
    }
    int enable;
    if(strcmp(argv[0], "on") == 0) {
        enable = 1;
    } else if(strcmp(argv[0], "off") == 0) {
        enable = 0;
    } else {
        fprintf(stderr, "Esperado 'on' ou 'off'\n");
        return -1;
    }
    uint8_t read_buf[56];
    uint8_t write_buf[56];
    if(read_config(fd, 0x04, sizeof(read_buf), read_buf) < 0) {
        return -1;
    }
    write_buf_from_read(read_buf, write_buf, sizeof(read_buf));
    write_buf[offset] = (uint8_t)((write_buf[offset] & ~mask) | (enable ? mask : 0));
    set_checksum(write_buf, 3, 49, 50);
    return write_config(fd, write_buf, sizeof(write_buf));
}

static const struct {
    const char *name;
    int slot;
    uint8_t macro_slot;
} xenta_buttons[] = {
    {"LMB", 0, 0}, {"RMB", 1, 5}, {"Wheel", 2, 9},
    {"DPI", 3, 13}, {"MOUSE4", 6, 17}, {"MOUSE5", 7, 21},
};

static int
button_slot(const char *name) {
    if(strcmp(name, "MiddleButton") == 0) return 2;
    for(size_t i = 0; i < sizeof(xenta_buttons) / sizeof(xenta_buttons[0]); i++) {
        if(strcmp(name, xenta_buttons[i].name) == 0) return xenta_buttons[i].slot;
    }
    return -1;
}

static const struct {
    const char *name;
    uint8_t code[3];
} actions[] = {
        {"LeftClick",       {0x02, 0x00, 0x00}},
        {"RightClick",      {0x03, 0x00, 0x00}},
        {"MiddleClick",     {0x04, 0x00, 0x00}},
        {"Backward",        {0x05, 0x00, 0x00}},
        {"Forward",         {0x06, 0x00, 0x00}},
        {"DoubleClick",     {0x07, 0x00, 0x00}},
        {"DPILoop",         {0x0d, 0x00, 0x00}},
        {"DPI+",            {0x0e, 0x00, 0x00}},
        {"DPI-",            {0x0f, 0x00, 0x00}},
        {"Media/Prev-Track",{0x16, 0x00, 0x00}},
        {"Media/Next-Track",{0x17, 0x00, 0x00}},
        {"Media/PlayPause", {0x18, 0x00, 0x00}},
        {"Media/Stop",      {0x19, 0x00, 0x00}},
        {"Media/Mute",      {0x1a, 0x00, 0x00}},
        {"Media/Volume+",   {0x1b, 0x00, 0x00}},
        {"Media/Volume-",   {0x1c, 0x00, 0x00}},
        {"Media/Calculator",{0x1d, 0x00, 0x00}},
        {"Media/Mail",      {0x1e, 0x00, 0x00}},
        {"Disable",         {0x01, 0x00, 0x00}},
};

static int
key_action(const char *name, uint8_t out[3]) {
    if(strncmp(name, "Shortcut:", 9) == 0 && strlen(name) == 13) {
        char encoded[7] = {'1', '1', name[9], name[10], name[11], name[12], '\0'};
        uint32_t code;
        if(parse_hex_color_x(encoded, &code) == 0 && (code & 0xff) >= 4 && (code & 0xff) <= 0x73) {
            out[0] = 0x11;
            out[1] = (uint8_t)(code >> 8);
            out[2] = (uint8_t)code;
            return 0;
        }
        return -1;
    }
    if(strcmp(name, "TrippleClick") == 0) name = "DoubleClick";
    for(size_t i = 0; i < sizeof(actions) / sizeof(actions[0]); i++) {
        if(strcmp(name, actions[i].name) == 0) {
            memcpy(out, actions[i].code, 3);
            return 0;
        }
    }
    return -1;
}

static int
cmd_get_bindings(int fd) {
    uint8_t buf[59];
    if(read_config(fd, 0x08, sizeof(buf), buf) < 0) {
        fprintf(stderr, "Falha ao ler mapa de botoes\n");
        return -1;
    }
    printf("{");
    for(size_t i = 0; i < sizeof(xenta_buttons) / sizeof(xenta_buttons[0]); i++) {
        const uint8_t *code = &buf[2 + xenta_buttons[i].slot * 3];
        const char *action = NULL;
        for(size_t j = 0; j < sizeof(actions) / sizeof(actions[0]); j++) {
            if(memcmp(code, actions[j].code, 3) == 0) {
                action = actions[j].name;
                break;
            }
        }
        printf("%s\"%s\": ", i ? ", " : "", xenta_buttons[i].name);
        if(action) printf("\"%s\"", action);
        else if(code[0] == 0x11 && code[2] >= 4 && code[2] <= 0x73) {
            printf("\"Shortcut:%02x%02x\"", code[1], code[2]);
        }
        else if((code[0] == 0x12 || code[0] == 0x3a) && code[1] == 0) {
            printf("\"Macro:%u\"", code[2]);
        }
        else printf("null");
    }
    printf("}\n");
    return 0;
}

static int
read_button_map(int fd, uint8_t map[59]) {
    uint8_t read_buf[59];
    if(read_config(fd, 0x08, sizeof(read_buf), read_buf) < 0) {
        fprintf(stderr, "Falha ao ler mapa de botoes\n");
        return -1;
    }
    write_buf_from_read(read_buf, map, sizeof(read_buf));
    return 0;
}

static int
write_button_map(int fd, uint8_t map[59], int slot, const uint8_t action[3]) {
    memcpy(&map[3 + slot * 3], action, 3);
    set_checksum(map, 3, 56, 57);
    return write_config(fd, map, 59);
}

static int
cmd_bind(int fd, int argc, char **argv) {
    if(argc < 2) {
        usage();
        return -1;
    }
    int slot = button_slot(argv[0]);
    uint8_t action[3];
    if(slot < 0) {
        fprintf(stderr, "Botao desconhecido: %s\n", argv[0]);
        return -1;
    }
    if(key_action(argv[1], action) < 0) {
        fprintf(stderr, "Tecla nao suportada neste hardware: %s\n", argv[1]);
        return -1;
    }
    if(slot == 0 && action[0] != 0x02) {
        fprintf(stderr, "O botao esquerdo precisa permanecer como LeftClick\n");
        return -1;
    }
    uint8_t map[59];
    if(read_button_map(fd, map) < 0) return -1;
    return write_button_map(fd, map, slot, action);
}

static int
encode_macro(uint8_t slot, int argc, char **argv, uint8_t payload[111]) {
    if(argc < 2 || argc > MACRO_EVENT_LIMIT) return -1;
    int held = 0;
    uint8_t down[256] = {0};
    /* MS_14 uses a 111-byte frame with event data starting at byte 9. */
    memset(payload, 0, 111);
    payload[0] = MACRO_REPORT_ID;
    payload[1] = 111;
    payload[2] = slot;
    payload[7] = 1;
    payload[8] = (uint8_t)argc;
    for(int i = 0; i < argc; i++) {
        const char *event = argv[i];
        if(event[0] != '+' && event[0] != '-') return -1;
        int press = event[0] == '+';
        char *separator;
        long key = strtol(event + 1, &separator, 10);
        int delay;
        if(separator == event + 1 || *separator != ':' ||
           !((key >= 4 && key <= 0x73) || (key >= 0xe0 && key <= 0xe7)) ||
           parse_int(separator + 1, 0, MACRO_DELAY_LIMIT_MS, &delay) < 0 || delay % 10 != 0 ||
           down[key] == press) {
            return -1;
        }
        down[key] = (uint8_t)press;
        held += press ? 1 : -1;
        payload[9 + 2 * i] = (uint8_t)(delay | (press ? 0x01 : 0x81));
        payload[10 + 2 * i] = (uint8_t)key;
    }
    if(held != 0) return -1;
    set_checksum(payload, 3, 108, 109);
    return 0;
}

static int
cmd_macro(int fd, int argc, char **argv, uint16_t pid) {
    if(pid != M800_RGB_PID) {
        fprintf(stderr, "Conecte o M800 3395 RGB por cabo USB para gravar macros\n");
        return -1;
    }
    int slot = -1;
    uint8_t macro_slot = 0;
    if(argc > 0) {
        for(size_t i = 0; i < sizeof(xenta_buttons) / sizeof(xenta_buttons[0]); i++) {
            if(strcmp(argv[0], xenta_buttons[i].name) == 0) {
                slot = xenta_buttons[i].slot;
                macro_slot = xenta_buttons[i].macro_slot;
                break;
            }
        }
    }
    uint8_t payload[111];
    if(macro_slot == 0 || encode_macro(macro_slot, argc - 1, argv + 1, payload) < 0) {
        fprintf(stderr, "Use macro <RMB|Wheel|DPI|MOUSE4|MOUSE5> +tecla:ms -tecla:ms ...\n"
                        "Limite de 50 eventos e pausas de ate 120 ms em passos de 10. Solte todas as teclas no final.\n");
        return -1;
    }
    uint8_t map[59];
    if(read_button_map(fd, map) < 0) return -1;

    /* The wired transport sends two 60-byte chunks, padding the last one. */
    size_t offset = 3;
    for(uint8_t part = 0; offset < sizeof(payload); part++) {
        uint8_t packet[MACRO_REPORT_SIZE] = {MACRO_REPORT_ID, MACRO_REPORT_SIZE, macro_slot, part};
        size_t remaining = sizeof(payload) - offset;
        size_t size = remaining > sizeof(packet) - 4 ? sizeof(packet) - 4 : remaining;
        memcpy(packet + 4, payload + offset, size);
        if(set_feature(fd, packet, sizeof(packet)) < 0) {
            fprintf(stderr, "Falha ao gravar o bloco %u da macro: %s\n", part + 1, strerror(errno));
            return -1;
        }
        offset += size;
        usleep(200000);
    }
    const uint8_t action[3] = {0x12, 0, macro_slot};
    return write_button_map(fd, map, slot, action);
}

static int
cmd_set(int fd, int argc, char **argv, uint16_t pid) {
    if(argc < 1) {
        usage();
        return -1;
    }
    if(strcmp(argv[0], "poll") == 0) {
        return cmd_set_poll(fd, argc - 1, argv + 1);
    }
    if(strcmp(argv[0], "dpi") == 0) {
        return cmd_set_dpi(fd, argc - 1, argv + 1);
    }
    if(strcmp(argv[0], "dpi-colors") == 0) {
        return cmd_set_colors(fd, argc - 1, argv + 1);
    }
    if(strcmp(argv[0], "LOD") == 0) {
        return cmd_set_lod(fd, argc - 1, argv + 1);
    }
    if(strcmp(argv[0], "debounce-time") == 0) {
        return cmd_set_debounce(fd, argc - 1, argv + 1);
    }
    if(strcmp(argv[0], "powerdown-time") == 0) {
        return cmd_set_powerdown(fd, argc - 1, argv + 1, pid);
    }
    if(strcmp(argv[0], "motion-sync") == 0 || strcmp(argv[0], "motion-wakeup") == 0) {
        return cmd_set_sensor_flag(fd, argc - 1, argv + 1, is_m800_rgb(pid) ? 7 : 4, 0x01);
    }
    if(strcmp(argv[0], "ripple-control") == 0 && is_m800_rgb(pid)) {
        return cmd_set_sensor_flag(fd, argc - 1, argv + 1, 4, 0x01);
    }
    if(strcmp(argv[0], "angle-snap") == 0 && is_m800_rgb(pid)) {
        return cmd_set_sensor_flag(fd, argc - 1, argv + 1, 6, 0x01);
    }
    if(strcmp(argv[0], "light-timeout") == 0 && is_m800_rgb(pid)) {
        return cmd_set_light_timeout(fd, argc - 1, argv + 1);
    }
    if(strcmp(argv[0], "light") == 0) {
        return cmd_set_light(fd, argc - 1, argv + 1);
    }
    fprintf(stderr, "Comando nao suportado: %s\n", argv[0]);
    return -1;
}

int
xenta_present(void) {
    uint16_t pid;
    int fd = hidraw_open_config(0, &pid);
    if(fd < 0) {
        return 0;
    }
    close(fd);
    return 1;
}

int
xenta_main(int argc, char **argv, int rgb_only) {
    if(argc < 2) {
        usage();
        return 0;
    }
    if(strcmp(argv[1], "list-keys") == 0) {
        for(size_t i = 0; i < sizeof(actions) / sizeof(actions[0]); i++) {
            printf("%s\n", actions[i].name);
        }
        return 0;
    }
    if(strcmp(argv[1], "list-buttons") == 0) {
        for(size_t i = 0; i < sizeof(xenta_buttons) / sizeof(xenta_buttons[0]); i++) {
            printf("%s\n", xenta_buttons[i].name);
        }
        return 0;
    }
    uint16_t pid;
    int fd = hidraw_open_config(rgb_only, &pid);
    if(fd < 0) {
        fprintf(stderr, "%s. Verifique a conexao e a regra udev.\n",
                rgb_only ? "M800 3395 RGB indisponivel" : "Mouse Xenta indisponivel");
        return 1;
    }
    if(flock(fd, LOCK_EX | LOCK_NB) < 0) {
        fprintf(stderr, "Nao foi possivel obter acesso exclusivo ao mouse\n");
        close(fd);
        return 1;
    }
    if(pid == XENTA_PID_RECEIVER && !receiver_has_m800(fd)) {
        fprintf(stderr, "M800 3395 RGB nao respondeu no receptor. Mova o mouse e tente novamente.\n");
        close(fd);
        return 1;
    }
    int result;
    if(strcmp(argv[1], "charge") == 0) {
        result = cmd_charge(fd);
    } else if(strcmp(argv[1], "get-config") == 0) {
        result = cmd_get_config(fd, pid);
    } else if(strcmp(argv[1], "get-bindings") == 0) {
        result = cmd_get_bindings(fd);
    } else if(strcmp(argv[1], "set") == 0) {
        result = cmd_set(fd, argc - 2, argv + 2, pid);
    } else if(strcmp(argv[1], "bind") == 0) {
        result = cmd_bind(fd, argc - 2, argv + 2);
    } else if(strcmp(argv[1], "macro") == 0) {
        result = cmd_macro(fd, argc - 2, argv + 2, pid);
    } else {
        usage();
        result = -1;
    }
    close(fd);
    if(result < 0) {
        fprintf(stderr, "Falha ao comunicar com o mouse\n");
    }
    return result < 0 ? 1 : 0;
}
