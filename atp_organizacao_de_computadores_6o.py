import ctypes

#0X00000 - 0x7FFFF = Memoria RAM
#0x80000 - 0x8FFFF VRAM(gravados via instrucao)
#0x90000 - 0x9FBFF Area reservada
#0x9FC00 - 0x9FFFF(Perifericos I/O)

RAM_INICIO, RAM_TAMANHO = 0x00000, 0x80000
VRAM_INICIO, VRAM_TAMANHO = 0x80000, 0x10000
RES_INICIO, RES_TAMANHO = 0x90000, 0x0FC00
IO_INICIO, IO_TAMANHO = 0x9FC00, 0x00400

COLUNAS = 32
TERMINAL_TX = 0x9FC00

NOMES_ABI = ["zero", "ra", "sp", "gp", "tp", "t0", "t1", "t2", "s0", "s1",
             "a0", "a1", "a2", "a3", "a4", "a5", "a6", "a7",
             "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11",
             "t3", "t4", "t5", "t6"]

#https://stackoverflow.com/questions/17166334/casting-between-integer-formats-with-python-ctypes
def u32(valor):
    return ctypes.c_uint32(valor).value

def s32(valor):
    return ctypes.c_int32(valor).value

#extensao de sinal: se o bit mais a esquerda eh 1 completa com 1
def sext(valor, bits):
    valor &= (1 << bits) - 1
    return ctypes.c_int32(valor << (32 - bits)).value >> (32 - bits)


class BusError(Exception):
    pass

class InstrucaoIlegal(Exception):
    pass


class Memoria:
    #matriz com 32 colunas, cada faixa do mapa de memoria eh uma instancia
    def __init__(self, nome, base, tamanho, permissao="RW"):
        self.nome, self.base, self.tamanho, self.permissao = nome, base, tamanho, permissao
        self.linhas = tamanho // COLUNAS
        self.matriz = ((ctypes.c_uint8 * COLUNAS) * self.linhas)()

    def contem(self, addr, n=1):
        return self.base <= addr and addr + n <= self.base + self.tamanho

    #little-endian
    def ler(self, addr, n):
        valor = 0
        for i in range(n):
            off = addr - self.base + i
            valor |= self.matriz[off // COLUNAS][off % COLUNAS] << (8 * i)
        return valor

    def escrever(self, addr, valor, n):
        for i in range(n):
            off = addr - self.base + i
            self.matriz[off // COLUNAS][off % COLUNAS] = (valor >> (8 * i)) & 0xFF


class VRAM(Memoria):
    def __init__(self):
        super().__init__("VRAM", VRAM_INICIO, VRAM_TAMANHO)

    #E/S programada: mostra no terminal o conteudo da VRAM em ASCII
    def exibir(self, titulo="VRAM", linhas=8):
        print(titulo)
        print("+" + "-" * COLUNAS + "+")
        for l in range(linhas):
            print("|" + "".join(chr(b) if 32 <= b < 127 else " " for b in self.matriz[l]) + "|")
        print("+" + "-" * COLUNAS + "+")


class Perifericos(Memoria):
    def __init__(self):
        super().__init__("Perifericos", IO_INICIO, IO_TAMANHO)

    def escrever(self, addr, valor, n):
        #byte escrito em TERMINAL_TX aparece no terminal
        if addr == TERMINAL_TX:
            print(chr(valor & 0xFF), end="", flush=True)
        else:
            super().escrever(addr, valor, n)


class Barramento:
    #endereco e dados: 32 bits; controle: R (leitura) ou W (escrita) + permissao do bloco
    def __init__(self):
        self.ram = Memoria("RAM", RAM_INICIO, RAM_TAMANHO)
        self.vram = VRAM()
        self.reservada = Memoria("Reservada", RES_INICIO, RES_TAMANHO, permissao="")
        self.io = Perifericos()
        self.dispositivos = [self.ram, self.vram, self.reservada, self.io]
        self.endereco, self.dados, self.controle = 0, 0, None

    def selecionar(self, addr, n, controle):
        for d in self.dispositivos:
            if d.contem(addr, n):
                if controle not in d.permissao:
                    raise BusError(f"{d.nome} nao permite {controle} em 0x{addr:08X}")
                return d
        raise BusError(f"endereco 0x{addr:08X} fora do mapa")

    def ler(self, addr, n):
        addr = u32(addr)
        self.endereco, self.controle = addr, "R"
        self.dados = self.selecionar(addr, n, "R").ler(addr, n)
        return self.dados

    def escrever(self, addr, valor, n):
        addr = u32(addr)
        self.endereco, self.controle = addr, "W"
        self.dados = valor & ((1 << (8 * n)) - 1)
        self.selecionar(addr, n, "W").escrever(addr, self.dados, n)

    def read8(self, addr): return self.ler(addr, 1)
    def read16(self, addr): return self.ler(addr, 2)
    def read32(self, addr): return self.ler(addr, 4)
    def write8(self, addr, valor): self.escrever(addr, valor, 1)
    def write16(self, addr, valor): self.escrever(addr, valor, 2)
    def write32(self, addr, valor): self.escrever(addr, valor, 4)

    def carregar(self, addr, palavras):
        for i, palavra in enumerate(palavras):
            self.write32(addr + 4 * i, palavra)


class CPU:
    def __init__(self, bus):
        self.bus = bus
        self.pc = ctypes.c_uint32(0)
        self.regs = [0] * 32
        self.regs[2] = RAM_INICIO + RAM_TAMANHO      #sp no topo da RAM
        self.ciclos = 0
        self.parada = False
        self.codigo_saida = 0

    #x0 sempre zero
    def escreve(self, rd, valor):
        if rd != 0:
            self.regs[rd] = u32(valor)


    def imm_gen(self, inst):
        opcode = inst & 0x7F
        #TIPO I
        if opcode in (0x13, 0x03, 0x67):
            return sext(inst >> 20, 12)
        #TIPO S
        if opcode == 0x23:
            return sext(((inst >> 25) << 5) | ((inst >> 7) & 0x1F), 12)
        #TIPO B
        if opcode == 0x63:
            imm = (((inst >> 31) & 1) << 12) | (((inst >> 7) & 1) << 11) \
                | (((inst >> 25) & 0x3F) << 5) | (((inst >> 8) & 0xF) << 1)
            return sext(imm, 13)
        #TIPO U
        if opcode in (0x37, 0x17):
            return s32(inst & 0xFFFFF000)
        #TIPO J
        if opcode == 0x6F:
            imm = (((inst >> 31) & 1) << 20) | (((inst >> 12) & 0xFF) << 12) \
                | (((inst >> 20) & 1) << 11) | (((inst >> 21) & 0x3FF) << 1)
            return sext(imm, 21)
        return 0

    def step(self):
        #1.) o contador de programa aponta para um endereco da memoria principal
        pc = self.pc.value
        #2.) o conteudo eh enviado para o processador
        inst = self.bus.read32(pc)

        #3.) o processador identifica qual instrucao deve ser executada
        opcode = inst & 0x7F
        rd, funct3, rs1, rs2, funct7 = (inst >> 7) & 0x1F, (inst >> 12) & 0x07, (inst >> 15) & 0x1F, (inst >> 20) & 0x1F, (inst >> 25) & 0x7F
        imm = self.imm_gen(inst)
        v1, v2 = self.regs[rs1], self.regs[rs2]
        prox_pc = u32(pc + 4)

        #4.) executa a instrucao
        match opcode:
            #Tipo-R
            case 0x33:
                if funct7 not in (0x00, 0x20) or (funct7 == 0x20 and funct3 not in (0x0, 0x5)):
                    raise InstrucaoIlegal(f"PC=0x{pc:08X} inst=0x{inst:08X}")
                #(ADD e SUB)
                if funct3 == 0x0:
                    self.escreve(rd, (v1 + v2) if funct7 == 0x00 else (v1 - v2))
                #SLL - SHIFT LEFT LOGICAL
                if funct3 == 0x1:
                    self.escreve(rd, v1 << (v2 & 0x1F))
                #SLT - SET LESS THAN
                if funct3 == 0x2:
                    self.escreve(rd, 1 if s32(v1) < s32(v2) else 0)
                #SLTU - SET LESS THAN unsigned, https://stackoverflow.com/questions/17166334/casting-between-integer-formats-with-python-ctypes
                if funct3 == 0x3:
                    self.escreve(rd, 1 if ctypes.c_uint32(v1).value < ctypes.c_uint32(v2).value else 0)
                #XOR
                if funct3 == 0x4:
                    self.escreve(rd, v1 ^ v2)
                #SRL E SRA
                if funct3 == 0x5:
                    self.escreve(rd, (v1 >> (v2 & 0x1F)) if funct7 == 0x00 else (s32(v1) >> (v2 & 0x1F)))
                #OR
                if funct3 == 0x6:
                    self.escreve(rd, v1 | v2)
                #AND
                if funct3 == 0x7:
                    self.escreve(rd, v1 & v2)

            #Tipo-I
            case 0x13:
                shamt = rs2
                #ADDI
                if funct3 == 0x0:
                    self.escreve(rd, v1 + imm)
                #SLTI
                if funct3 == 0x2:
                    self.escreve(rd, 1 if s32(v1) < imm else 0)
                #SLTIU
                if funct3 == 0x3:
                    self.escreve(rd, 1 if v1 < u32(imm) else 0)
                #XORI
                if funct3 == 0x4:
                    self.escreve(rd, v1 ^ u32(imm))
                #ORI
                if funct3 == 0x6:
                    self.escreve(rd, v1 | u32(imm))
                #ANDI
                if funct3 == 0x7:
                    self.escreve(rd, v1 & u32(imm))
                #SLLI Shift Left Logical Immediate
                if funct3 == 0x1:
                    if funct7 != 0x00:
                        raise InstrucaoIlegal(f"PC=0x{pc:08X} inst=0x{inst:08X}")
                    self.escreve(rd, v1 << shamt)
                #SRLI E SRAI
                if funct3 == 0x5:
                    if funct7 not in (0x00, 0x20):
                        raise InstrucaoIlegal(f"PC=0x{pc:08X} inst=0x{inst:08X}")
                    self.escreve(rd, (v1 >> shamt) if funct7 == 0x00 else (s32(v1) >> shamt))

            #Tipo-I (LOAD)
            case 0x03:
                endereco = u32(v1 + imm)
                #LB
                if funct3 == 0x0:
                    self.escreve(rd, sext(self.bus.read8(endereco), 8))
                #LH
                elif funct3 == 0x1:
                    self.escreve(rd, sext(self.bus.read16(endereco), 16))
                #LW
                elif funct3 == 0x2:
                    self.escreve(rd, self.bus.read32(endereco))
                #LBU
                elif funct3 == 0x4:
                    self.escreve(rd, self.bus.read8(endereco))
                #LHU
                elif funct3 == 0x5:
                    self.escreve(rd, self.bus.read16(endereco))
                else:
                    raise InstrucaoIlegal(f"PC=0x{pc:08X} inst=0x{inst:08X}")

            #Tipo-S (STORE)
            case 0x23:
                endereco = u32(v1 + imm)
                #SB
                if funct3 == 0x0:
                    self.bus.write8(endereco, v2)
                #SH
                elif funct3 == 0x1:
                    self.bus.write16(endereco, v2)
                #SW
                elif funct3 == 0x2:
                    self.bus.write32(endereco, v2)
                else:
                    raise InstrucaoIlegal(f"PC=0x{pc:08X} inst=0x{inst:08X}")

            #Tipo-B (BRANCH)
            case 0x63:
                #BEQ
                if funct3 == 0x0:
                    desvia = v1 == v2
                #BNE
                elif funct3 == 0x1:
                    desvia = v1 != v2
                #BLT
                elif funct3 == 0x4:
                    desvia = s32(v1) < s32(v2)
                #BGE
                elif funct3 == 0x5:
                    desvia = s32(v1) >= s32(v2)
                #BLTU
                elif funct3 == 0x6:
                    desvia = v1 < v2
                #BGEU
                elif funct3 == 0x7:
                    desvia = v1 >= v2
                else:
                    raise InstrucaoIlegal(f"PC=0x{pc:08X} inst=0x{inst:08X}")
                if desvia:
                    prox_pc = u32(pc + imm)

            #Tipo-J (JAL)
            case 0x6F:
                self.escreve(rd, prox_pc)
                prox_pc = u32(pc + imm)

            #Tipo-I (JALR)
            case 0x67:
                alvo = u32(v1 + imm) & 0xFFFFFFFE
                self.escreve(rd, prox_pc)
                prox_pc = alvo

            #Tipo-U (LUI)
            case 0x37:
                self.escreve(rd, imm)

            #Tipo-U (AUIPC)
            case 0x17:
                self.escreve(rd, pc + imm)

            #FENCE E FENCE.I (nao faz nada)
            case 0x0F:
                if funct3 not in (0x0, 0x1):
                    raise InstrucaoIlegal(f"PC=0x{pc:08X} inst=0x{inst:08X}")

            #ECALL E EBREAK (param a execucao, codigo de saida em a0)
            case 0x73:
                if inst in (0x00000073, 0x00100073):
                    self.parada, self.codigo_saida = True, self.regs[10]
                else:
                    raise InstrucaoIlegal(f"PC=0x{pc:08X} inst=0x{inst:08X}")

            case _:
                raise InstrucaoIlegal(f"PC=0x{pc:08X} inst=0x{inst:08X}")

        #5.) atualiza o ProgramCount
        self.pc.value = prox_pc
        self.regs[0] = 0
        self.ciclos += 1

    #n_video: a cada n instrucoes executadas mostra a VRAM no terminal
    def run(self, max_instrucoes=100000, n_video=None):
        while not self.parada and self.ciclos < max_instrucoes:
            self.step()
            if n_video and self.ciclos % n_video == 0:
                self.bus.vram.exibir(f"VRAM apos {self.ciclos} instrucoes")

    def dump(self):
        print(f"PC=0x{self.pc.value:08X}  instrucoes={self.ciclos}")
        for i in range(0, 32, 4):
            print("  ".join(f"{NOMES_ABI[j]:>4}=0x{self.regs[j]:08X}" for j in range(i, i + 4)))


#programa de teste (codigo de maquina RV32I) gerado a partir do assembly em comentario
#qualquer resultado errado salta para falha e escreve FAIL na VRAM
PROGRAMA_TESTE = [
    #inicio:
    0x00080137,  #lui sp, 0x80
    0xFF000293,  #addi t0, zero, -16
    0x00200393,  #addi t2, zero, 2
    0x00100E13,  #addi t3, zero, 1
    0x4022D313,  #srai t1, t0, 2
    0xFFC00F93,  #addi t6, zero, -4
    0x29F31863,  #bne t1, t6, falha
    0x01C2D313,  #srli t1, t0, 28
    0x00F00F93,  #addi t6, zero, 15
    0x29F31263,  #bne t1, t6, falha
    0x00129313,  #slli t1, t0, 1
    0xFE000F93,  #addi t6, zero, -32
    0x27F31C63,  #bne t1, t6, falha
    0x00729333,  #sll t1, t0, t2
    0xFC000F93,  #addi t6, zero, -64
    0x27F31663,  #bne t1, t6, falha
    0x4072D333,  #sra t1, t0, t2
    0xFFC00F93,  #addi t6, zero, -4
    0x27F31063,  #bne t1, t6, falha
    0x0072D333,  #srl t1, t0, t2
    0x40000FB7,  #lui t6, 262144
    0xFFCF8F93,  #addi t6, t6, -4
    0x25F31863,  #bne t1, t6, falha
    0x01C2A333,  #slt t1, t0, t3
    0x25C31463,  #bne t1, t3, falha
    0x01C2B333,  #sltu t1, t0, t3
    0x24031063,  #bne t1, zero, falha
    0xFF12A313,  #slti t1, t0, -15
    0x23C31C63,  #bne t1, t3, falha
    0xFF12B313,  #sltiu t1, t0, -15
    0x23C31863,  #bne t1, t3, falha
    0x01C2C333,  #xor t1, t0, t3
    0xFF100F93,  #addi t6, zero, -15
    0x23F31263,  #bne t1, t6, falha
    0x01C2E333,  #or t1, t0, t3
    0x21F31E63,  #bne t1, t6, falha
    0x01C2F333,  #and t1, t0, t3
    0x20031A63,  #bne t1, zero, falha
    0x00F2C313,  #xori t1, t0, 15
    0xFFF00F93,  #addi t6, zero, -1
    0x21F31463,  #bne t1, t6, falha
    0x0052E313,  #ori t1, t0, 5
    0xFF500F93,  #addi t6, zero, -11
    0x1FF31E63,  #bne t1, t6, falha
    0x03C2F313,  #andi t1, t0, 60
    0x03000F93,  #addi t6, zero, 48
    0x1FF31863,  #bne t1, t6, falha
    0x41C28333,  #sub t1, t0, t3
    0xFEF00F93,  #addi t6, zero, -17
    0x1FF31263,  #bne t1, t6, falha
    0x123452B7,  #lui t0, 0x12345
    0x00C2D313,  #srli t1, t0, 12
    0x00012FB7,  #lui t6, 18
    0x345F8F93,  #addi t6, t6, 837
    0x1DF31863,  #bne t1, t6, falha
    0x00000297,  #auipc t0, 0
    0x0040036F,  #jal t1, proximo
    #proximo:
    0x405303B3,  #sub t2, t1, t0
    0x00800E13,  #addi t3, zero, 8
    0x1BC39E63,  #bne t2, t3, falha
    0x00000297,  #auipc t0, 0
    0x01028293,  #addi t0, t0, 16
    0x00028367,  #jalr t1, 0(t0)
    0x1AC0006F,  #jal zero, falha
    0x406283B3,  #sub t2, t0, t1
    0x00400E13,  #addi t3, zero, 4
    0x1BC39063,  #bne t2, t3, falha
    0x00002937,  #lui s2, 2
    0x80FF82B7,  #lui t0, 528376
    0xF0128293,  #addi t0, t0, -255
    0x00592023,  #sw t0, 0(s2)
    0x00090303,  #lb t1, 0(s2)
    0x00100F93,  #addi t6, zero, 1
    0x19F31263,  #bne t1, t6, falha
    0x00190303,  #lb t1, 1(s2)
    0x07F00F93,  #addi t6, zero, 127
    0x17F31C63,  #bne t1, t6, falha
    0x00290303,  #lb t1, 2(s2)
    0xFFF00F93,  #addi t6, zero, -1
    0x17F31663,  #bne t1, t6, falha
    0x00294303,  #lbu t1, 2(s2)
    0x0FF00F93,  #addi t6, zero, 255
    0x17F31063,  #bne t1, t6, falha
    0x00390303,  #lb t1, 3(s2)
    0xF8000F93,  #addi t6, zero, -128
    0x15F31A63,  #bne t1, t6, falha
    0x00394303,  #lbu t1, 3(s2)
    0x08000F93,  #addi t6, zero, 128
    0x15F31463,  #bne t1, t6, falha
    0x00291303,  #lh t1, 2(s2)
    0xFFFF8FB7,  #lui t6, 1048568
    0x0FFF8F93,  #addi t6, t6, 255
    0x13F31C63,  #bne t1, t6, falha
    0x00295303,  #lhu t1, 2(s2)
    0x00008FB7,  #lui t6, 8
    0x0FFF8F93,  #addi t6, t6, 255
    0x13F31463,  #bne t1, t6, falha
    0x00092303,  #lw t1, 0(s2)
    0x12531063,  #bne t1, t0, falha
    0x00090023,  #sb zero, 0(s2)
    0x00091123,  #sh zero, 2(s2)
    0x00092303,  #lw t1, 0(s2)
    0x00008FB7,  #lui t6, 8
    0xF00F8F93,  #addi t6, t6, -256
    0x11F31463,  #bne t1, t6, falha
    0xFFF00293,  #addi t0, zero, -1
    0x00100313,  #addi t1, zero, 1
    0x0E628E63,  #beq t0, t1, falha
    0x00629463,  #bne t0, t1, b1
    0x0F40006F,  #jal zero, falha
    #b1:
    0x0062C463,  #blt t0, t1, b2
    0x0EC0006F,  #jal zero, falha
    #b2:
    0x00535463,  #bge t1, t0, b3
    0x0E40006F,  #jal zero, falha
    #b3:
    0x00536463,  #bltu t1, t0, b4
    0x0DC0006F,  #jal zero, falha
    #b4:
    0x0062F463,  #bgeu t0, t1, b5
    0x0D40006F,  #jal zero, falha
    #b5:
    0x0C534863,  #blt t1, t0, falha
    0x0C62E663,  #bltu t0, t1, falha
    0x0C62D463,  #bge t0, t1, falha
    0x0C537263,  #bgeu t1, t0, falha
    0x00528463,  #beq t0, t0, b6
    0x0BC0006F,  #jal zero, falha
    #b6:
    0x00000413,  #addi s0, zero, 0
    0x00100293,  #addi t0, zero, 1
    0x00B00313,  #addi t1, zero, 11
    #soma:
    0x00540433,  #add s0, s0, t0
    0x00128293,  #addi t0, t0, 1
    0xFE62CCE3,  #blt t0, t1, soma
    0x00500513,  #addi a0, zero, 5
    0x0B4000EF,  #jal ra, fatorial
    0x00050493,  #addi s1, a0, 0
    0x03700F93,  #addi t6, zero, 55
    0x09F41863,  #bne s0, t6, falha
    0x07800F93,  #addi t6, zero, 120
    0x09F49463,  #bne s1, t6, falha
    0x000809B7,  #lui s3, 0x80
    0x414D52B7,  #lui t0, 267477
    0xF5328293,  #addi t0, t0, -173
    0x0059A023,  #sw t0, 0(s3)
    0x03D00293,  #addi t0, zero, 61
    0x00598223,  #sb t0, 4(s3)
    0x00040513,  #addi a0, s0, 0
    0x00598593,  #addi a1, s3, 5
    0x0B8000EF,  #jal ra, imprime_decimal
    0x3D5442B7,  #lui t0, 251204
    0x14628293,  #addi t0, t0, 326
    0x0259A023,  #sw t0, 32(s3)
    0x00048513,  #addi a0, s1, 0
    0x02498593,  #addi a1, s3, 36
    0x0A0000EF,  #jal ra, imprime_decimal
    0x323352B7,  #lui t0, 205621
    0x65228293,  #addi t0, t0, 1618
    0x0459A023,  #sw t0, 64(s3)
    0x4B4F22B7,  #lui t0, 308466
    0x04928293,  #addi t0, t0, 73
    0x0459A223,  #sw t0, 68(s3)
    0x000A02B7,  #lui t0, 160
    0xC0028293,  #addi t0, t0, -1024
    0x04F00313,  #addi t1, zero, 79
    0x00628023,  #sb t1, 0(t0)
    0x04B00313,  #addi t1, zero, 75
    0x00628023,  #sb t1, 0(t0)
    0x00A00313,  #addi t1, zero, 10
    0x00628023,  #sb t1, 0(t0)
    0x0FF0000F,  #fence 
    0x0000100F,  #fence.i 
    0x00000513,  #addi a0, zero, 0
    0x00000073,  #ecall 
    #falha:
    0x000809B7,  #lui s3, 0x80
    0x4C4942B7,  #lui t0, 312468
    0x14628293,  #addi t0, t0, 326
    0x0A59A023,  #sw t0, 160(s3)
    0x00100513,  #addi a0, zero, 1
    0x00000073,  #ecall 
    #fatorial:
    0x00100293,  #addi t0, zero, 1
    0x00050313,  #addi t1, a0, 0
    #fat_loop:
    0x02030663,  #beq t1, zero, fat_fim
    0x00000393,  #addi t2, zero, 0
    0x00028E13,  #addi t3, t0, 0
    0x00030E93,  #addi t4, t1, 0
    #mul_loop:
    0x000E8863,  #beq t4, zero, mul_fim
    0x01C383B3,  #add t2, t2, t3
    0xFFFE8E93,  #addi t4, t4, -1
    0xFF5FF06F,  #jal zero, mul_loop
    #mul_fim:
    0x00038293,  #addi t0, t2, 0
    0xFFF30313,  #addi t1, t1, -1
    0xFD9FF06F,  #jal zero, fat_loop
    #fat_fim:
    0x00028513,  #addi a0, t0, 0
    0x00008067,  #jalr zero, 0(ra)
    #imprime_decimal:
    0xFF010113,  #addi sp, sp, -16
    0x00112623,  #sw ra, 12(sp)
    0x00000293,  #addi t0, zero, 0
    0x00A00313,  #addi t1, zero, 10
    #dec_loop:
    0x00050393,  #addi t2, a0, 0
    0x00000E13,  #addi t3, zero, 0
    #dec_sub:
    0x0063C863,  #blt t2, t1, dec_fim
    0x406383B3,  #sub t2, t2, t1
    0x001E0E13,  #addi t3, t3, 1
    0xFF5FF06F,  #jal zero, dec_sub
    #dec_fim:
    0x03038393,  #addi t2, t2, 48
    0x00510EB3,  #add t4, sp, t0
    0x007E8023,  #sb t2, 0(t4)
    0x00128293,  #addi t0, t0, 1
    0x000E0513,  #addi a0, t3, 0
    0xFC051AE3,  #bne a0, zero, dec_loop
    #dec_pop:
    0xFFF28293,  #addi t0, t0, -1
    0x00510EB3,  #add t4, sp, t0
    0x000EC383,  #lbu t2, 0(t4)
    0x00758023,  #sb t2, 0(a1)
    0x00158593,  #addi a1, a1, 1
    0xFE0296E3,  #bne t0, zero, dec_pop
    0x00C12083,  #lw ra, 12(sp)
    0x01010113,  #addi sp, sp, 16
    0x00008067,  #jalr zero, 0(ra)
]


if __name__ == "__main__":
    bus = Barramento()
    bus.carregar(0x0, PROGRAMA_TESTE)
    cpu = CPU(bus)
    cpu.run(max_instrucoes=20000, n_video=250)
    bus.vram.exibir("VRAM FINAL")
    cpu.dump()
