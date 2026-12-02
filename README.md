# Simulador de Computador RISC-V (RV32I)


## Sumário

1. [Visão geral](#1-visão-geral)
2. [Mapa de memória](#2-mapa-de-memória)
3. [Registradores e o PC](#3-registradores-e-o-pc)
4. [O ciclo da instrução](#4-o-ciclo-da-instrução)
5. [Como a instrução chega até a operação](#5-como-a-instrução-chega-até-a-operação)
6. [Exemplo passo a passo](#6-exemplo-passo-a-passo)
7. [Quando e como algo é gravado na memória](#7-quando-e-como-algo-é-gravado-na-memória)
8. [O barramento](#8-o-barramento)
9. [A saída: VRAM, terminal e fim do programa](#9-a-saída-vram-terminal-e-fim-do-programa)
10. [Instruções implementadas](#10-instruções-implementadas)
11. [Como executar](#11-como-executar)
12. [Limitações](#12-limitações)

---

## 1. Visão geral

Um computador (arquitetura de von Neumann) tem quatro blocos: **CPU**, **memória**, **barramento** e **entrada/saída**. Programa e dados ficam na mesma memória. A CPU não "sabe" onde está o programa: ela só segue um endereço (o PC), busca o que está lá, interpreta como instrução e executa.

```
          +-----------------------------------------------+
          |                      CPU                      |
          |   PC     Registradores x0..x31     ULA        |
          +----------------------+------------------------+
                                 |
   ==============================+===============================  BARRAMENTO
     linhas de endereco (32)  |  dados (32)  |  controle (R/W)
   ==========+====================+==================+===========
             |                    |                  |
     +-------+------+     +-------+------+   +-------+--------+
     |     RAM      |     |     VRAM     |   |  Perifericos   |
     | 0x00000-7FFFF|     | 0x80000-8FFFF|   | 0x9FC00-9FFFF  |
     +--------------+     +--------------+   +----------------+
```

No código, cada bloco é uma classe:

| Bloco | Classe | O que faz |
|---|---|---|
| CPU | `CPU` | Busca, decodifica e executa instruções; guarda PC e registradores |
| Barramento | `Barramento` | Liga a CPU aos blocos; escolhe quem responde a cada endereço |
| RAM / reservada | `Memoria` | Matriz de bytes com 32 colunas |
| VRAM | `VRAM` | Memória que pode ser mostrada no terminal como texto |
| Periféricos | `Perifericos` | Terminal (um byte escrito em `0x9FC00` aparece na tela) |

A CPU é de **ciclo único**: cada chamada de `step()` executa uma instrução inteira, do início ao fim, antes de começar a próxima.

---

## 2. Mapa de memória

| Faixa de endereços | Conteúdo | Observação |
|---|---|---|
| `0x00000 - 0x7FFFF` | RAM (programa, dados, pilha, heap) | 512 KB |
| `0x80000 - 0x8FFFF` | VRAM | 64 KB, gravada com instruções de store |
| `0x90000 - 0x9FBFF` | Reservada | qualquer acesso gera `BusError` |
| `0x9FC00 - 0x9FFFF` | Periféricos (E/S mapeada) | `0x9FC00` = terminal (TX) |

**E/S mapeada em memória** significa que não existem instruções especiais de entrada e saída: o programa usa as mesmas instruções de `load`/`store`, e o endereço decide se o dado vai para a RAM, para a tela (VRAM) ou para um periférico.

Cada faixa é uma matriz de **32 colunas**. Um endereço vira posição na matriz assim:

```
linha  = (endereco - base_da_faixa) // 32
coluna = (endereco - base_da_faixa) %  32
```

Exemplo: o endereço `0x80021` está na VRAM, linha 1, coluna 1.

O armazenamento é **little-endian**: o byte menos significativo de uma palavra fica no menor endereço. Se a palavra `0x414D4F53` é gravada em `0x80000`, os bytes ficam assim:

```
endereco   0x80000  0x80001  0x80002  0x80003
byte         0x53     0x4F     0x4D     0x41
caractere     'S'      'O'      'M'      'A'     -> aparece "SOMA" na tela
```

---

## 3. Registradores e o PC

### Registradores (`self.regs`)

A CPU tem **32 registradores de 32 bits**, de `x0` a `x31`. Eles são a memória mais rápida da CPU: toda conta acontece entre registradores. Cada um tem um apelido (nome ABI) que indica seu uso por convenção:

| Registrador | Nome | Uso |
|---|---|---|
| x0 | zero | Constante 0 (**nunca muda**) |
| x1 | ra | Endereço de retorno |
| x2 | sp | Ponteiro da pilha |
| x3 | gp | Ponteiro global |
| x4 | tp | Ponteiro de thread |
| x5 - x7 | t0 - t2 | Temporários |
| x8 | s0 / fp | Salvo / ponteiro de quadro |
| x9 | s1 | Salvo |
| x10 - x11 | a0 - a1 | Argumentos / valores de retorno |
| x12 - x17 | a2 - a7 | Argumentos |
| x18 - x27 | s2 - s11 | Salvos |
| x28 - x31 | t3 - t6 | Temporários |

Pontos importantes sobre o código:

- `x0` é sempre zero. Em `escreve()` uma escrita nele é ignorada, e no fim de cada `step()` há `self.regs[0] = 0` por segurança.
- Os valores são guardados como inteiros **sem sinal** de 32 bits (`u32`). Quando uma instrução precisa interpretar o valor **com sinal** (complemento de 2), usa-se `s32`. Por exemplo, `0xFFFFFFF0` é `4294967280` sem sinal e `-16` com sinal.
- Na inicialização, `sp` aponta para o topo da RAM (`0x80000`). A pilha cresce para baixo.

### Contador de programa (PC)

O **PC** (Program Counter, `self.pc`) é um registrador especial que guarda **o endereço da próxima instrução**. Ele não faz parte de `x0..x31`: não pode ser lido nem escrito por uma instrução comum, só alterado por desvios (`branch`, `jal`, `jalr`).

- Começa em `0x00000` (o programa de teste é carregado nesse endereço).
- Por padrão, avança **+4** a cada instrução, porque toda instrução RV32I tem 32 bits (4 bytes).
- Desvios substituem esse `+4` por outro endereço.

---

## 4. O ciclo da instrução

Toda instrução passa pelas mesmas etapas. É isso que `step()` faz, na ordem:

```
   +--------+    +--------------+    +----------+    +---------------------+    +-------------+
   | BUSCA  | -> | DECODIFICA   | -> | EXECUTA  | -> | MEMORIA / REGISTRO  | -> | ATUALIZA PC |
   +--------+    +--------------+    +----------+    +---------------------+    +-------------+
```

| Etapa | O que acontece | No código |
|---|---|---|
| 1. Busca | O PC aponta um endereço da memória principal | `pc = self.pc.value` |
| 2. Leitura | O conteúdo (32 bits) desse endereço é enviado à CPU pelo barramento | `inst = self.bus.read32(pc)` |
| 3. Decodificação | Os bits são separados em campos; o `opcode` diz o tipo de instrução | `opcode`, `rd`, `funct3`, `rs1`, `rs2`, `funct7`, `imm_gen()` |
| 3b. Leitura dos registradores | Os valores de `rs1` e `rs2` são lidos | `v1, v2 = self.regs[rs1], self.regs[rs2]` |
| 4. Execução | A operação é feita (conta, comparação, endereço, desvio) | `match opcode: ...` |
| 5. Acesso à memória | Só `load` e `store` fazem | `self.bus.read8/16/32`, `write8/16/32` |
| 6. Escrita no registrador | O resultado vai para `rd` | `self.escreve(rd, ...)` |
| 7. Atualização do PC | `PC + 4`, ou o alvo do desvio | `self.pc.value = prox_pc` |

Antes de executar, `step()` já calcula `prox_pc = pc + 4`. Se a instrução for um desvio tomado, `prox_pc` é substituído pelo endereço de destino. Só no final, depois que tudo terminou, o PC é atualizado.

Esse é o **ciclo de busca e execução** da disciplina. No simulador ele se repete dentro de `run()`:

```python
while not self.parada and self.ciclos < max_instrucoes:
    self.step()
    if n_video and self.ciclos % n_video == 0:
        self.bus.vram.exibir(...)      # E/S programada
```

---

## 5. Como a instrução chega até a operação

Uma instrução é só um número de 32 bits. Não há nada escrito nele dizendo "isto é um ADD": é a **posição dos bits** que define o significado. O RV32I usa seis formatos, sempre com os campos nos mesmos lugares:

```
 31        25 24    20 19    15 14  12 11         7 6       0
+------------+--------+--------+------+------------+---------+
|   funct7   |  rs2   |  rs1   |funct3|     rd     | opcode  |  Tipo R
+------------+--------+--------+------+------------+---------+
|        imm[11:0]    |  rs1   |funct3|     rd     | opcode  |  Tipo I
+------------+--------+--------+------+------------+---------+
| imm[11:5]  |  rs2   |  rs1   |funct3| imm[4:0]   | opcode  |  Tipo S
+------------+--------+--------+------+------------+---------+
|imm[12|10:5]|  rs2   |  rs1   |funct3|imm[4:1|11] | opcode  |  Tipo B
+------------+--------+--------+------+------------+---------+
|             imm[31:12]                |     rd     | opcode  |  Tipo U
+---------------------------------------+------------+---------+
|        imm[20|10:1|11|19:12]           |     rd     | opcode  |  Tipo J
+---------------------------------------+------------+---------+
```

O caminho da instrução até a operação tem três níveis de decisão:

1. **`opcode`** (bits 6:0) escolhe a família. É o `match opcode:` do código:

   | opcode | Família |
   |---|---|
   | `0x33` | Tipo R: aritmética/lógica entre dois registradores |
   | `0x13` | Tipo I: aritmética/lógica com imediato |
   | `0x03` | Tipo I: loads |
   | `0x23` | Tipo S: stores |
   | `0x63` | Tipo B: desvios condicionais |
   | `0x6F` | Tipo J: `JAL` |
   | `0x67` | Tipo I: `JALR` |
   | `0x37` / `0x17` | Tipo U: `LUI` / `AUIPC` |
   | `0x0F` | `FENCE` / `FENCE.I` |
   | `0x73` | `ECALL` / `EBREAK` |

2. **`funct3`** (bits 14:12) escolhe a operação dentro da família. No Tipo R, por exemplo: `0` = ADD/SUB, `1` = SLL, `2` = SLT, `3` = SLTU, `4` = XOR, `5` = SRL/SRA, `6` = OR, `7` = AND.

3. **`funct7`** (bits 31:25) desempata operações que têm o mesmo `funct3`: `0x00` é ADD/SRL e `0x20` é SUB/SRA.

Se a combinação não existe no RV32I, o simulador levanta `InstrucaoIlegal`.

### O gerador de imediato (`imm_gen`)

O valor constante (imediato) de uma instrução vem "picotado" em pedaços de bits diferentes, dependendo do formato. O `imm_gen()` (bloco **Imm Gen** da Figura 5 do enunciado) remonta o número e faz a **extensão de sinal**: se o bit mais à esquerda é 1, completa com 1s até 32 bits. É assim que um imediato de 12 bits `0xFF0` vira `-16`.

Dois detalhes que costumam gerar erros:

- Nos desvios (B) e no `JAL` (J), o bit 0 do imediato não existe: o deslocamento é sempre par.
- Nos shifts imediatos (`SLLI`, `SRLI`, `SRAI`), o "imediato" na verdade é `funct7` + `shamt` (quantidade de bits a deslocar, em `rs2`). Por isso o código usa `shamt = rs2` e confere `funct7`.

---

## 6. Exemplo passo a passo

Estas são as primeiras instruções do programa de teste, executadas pelo simulador.

| PC | Instrução (hex) | Assembly | PC seguinte | Registradores alterados |
|---|---|---|---|---|
| `0x000` | `0x00080137` | `lui sp, 0x80` | `0x004` | nenhum (sp já valia `0x80000`) |
| `0x004` | `0xFF000293` | `addi t0, zero, -16` | `0x008` | t0 = `0xFFFFFFF0` |
| `0x008` | `0x00200393` | `addi t2, zero, 2` | `0x00C` | t2 = `0x00000002` |
| `0x00C` | `0x00100E13` | `addi t3, zero, 1` | `0x010` | t3 = `0x00000001` |
| `0x010` | `0x4022D313` | `srai t1, t0, 2` | `0x014` | t1 = `0xFFFFFFFC` |
| `0x014` | `0xFFC00F93` | `addi t6, zero, -4` | `0x018` | t6 = `0xFFFFFFFC` |
| `0x018` | `0x29F31863` | `bne t1, t6, falha` | `0x01C` | nenhum (desvio **não** tomado) |

### Seguindo `addi t0, zero, -16` em detalhe

Valor na memória: `0xFF000293`.

**1. Busca.** O PC vale `0x004`. A CPU coloca `0x004` no barramento de endereços, com o controle em "leitura". A RAM responde com os 4 bytes dali, que o barramento entrega como `0xFF000293`.

**2. Decodificação.** Em binário:

```
111111110000 00000 000 00101 0010011
   imm        rs1  f3   rd    opcode
```

- `opcode = 0x13` -> Tipo I, aritmética com imediato
- `funct3 = 0` -> `ADDI`
- `rd = 5` -> `t0`
- `rs1 = 0` -> `zero`
- `imm`: os 12 bits `111111110000` = `0xFF0`; o bit mais à esquerda é 1, então a extensão de sinal dá **-16**

**3. Leitura dos registradores.** `v1 = regs[0] = 0`.

**4. Execução.** A ULA calcula `v1 + imm = 0 + (-16) = -16`.

**5. Memória.** Nenhum acesso (não é load nem store).

**6. Escrita no registrador.** `escreve(5, -16)` converte para 32 bits sem sinal e grava `regs[5] = 0xFFFFFFF0`.

**7. PC.** Não é desvio, então `PC = 0x004 + 4 = 0x008`.

### Seguindo um desvio: `bne t1, t6, falha`

`0x29F31863` tem `opcode = 0x63` (Tipo B), `funct3 = 1` (`BNE`), `rs1 = 6` (t1), `rs2 = 31` (t6) e imediato `+656` (distância até o rótulo `falha`, em `0x2A8`).

A CPU lê t1 e t6 (ambos `0xFFFFFFFC`) e compara. Como são **iguais**, `BNE` não desvia, e o PC segue em `0x018 + 4 = 0x01C`. Se fossem diferentes, o PC seria `0x018 + 656 = 0x2A8`, onde o programa escreve `FAIL` na VRAM e termina com código 1. O destino de um desvio é sempre **relativo ao endereço da própria instrução**.

---

## 7. Quando e como algo é gravado na memória

Esta é a regra principal: **só as instruções de store (`SB`, `SH`, `SW`) gravam na memória.** Todas as outras (soma, comparação, shift, `lui`, `jal`, loads etc.) gravam apenas em registradores.

| Tipo de instrução | Lê da memória? | Grava na memória? | Grava em registrador? |
|---|---|---|---|
| Aritmética / lógica / comparação | Não | Não | Sim (`rd`) |
| `LB LH LW LBU LHU` | **Sim** | Não | Sim (`rd`) |
| `SB SH SW` | Não | **Sim** | Não |
| `BEQ BNE BLT ...` | Não | Não | Não (só muda o PC) |
| `JAL` / `JALR` | Não | Não | Sim (`rd` = endereço de retorno) |

### Como um store acontece

Exemplo do programa de teste, o primeiro store na VRAM (`sw t0, 0(s3)`, em `PC = 0x230`, `inst = 0x0059A023`). Antes dele, `s3 = 0x80000` e `t0 = 0x414D4F53` (`"SOMA"`).

1. **Decodifica:** `opcode = 0x23` (Tipo S), `funct3 = 2` (`SW`), `rs1 = 19` (s3), `rs2 = 5` (t0), `imm = 0`.
2. **Lê os registradores:** `v1 = s3 = 0x80000` (base) e `v2 = t0 = 0x414D4F53` (dado a gravar).
3. **Calcula o endereço:** `endereco = v1 + imm = 0x80000`.
4. **Escreve pelo barramento:** `self.bus.write32(0x80000, 0x414D4F53)`.
5. **O barramento decodifica o endereço:** `0x80000` pertence à VRAM, e a VRAM aceita escrita (`"W"` na permissão).
6. **A VRAM grava os 4 bytes** na matriz, do menos para o mais significativo: linha 0, colunas 0 a 3.
7. **O PC avança** para `0x234`.

Tamanhos: `SB` grava 1 byte (os 8 bits menores do registrador), `SH` grava 2 bytes e `SW` grava 4.

### Como um load acontece

O load faz o caminho inverso: calcula `endereco = rs1 + imm`, pede o dado pelo barramento e grava o resultado em `rd`. `LB` e `LH` fazem **extensão de sinal** (um byte `0xFF` vira `-1`), enquanto `LBU` e `LHU` completam com zeros (`0xFF` vira `255`).

### E os registradores, quando são gravados?

Dentro do mesmo `step()`, no fim da execução, por `escreve(rd, valor)`. Ela converte o valor para 32 bits e ignora a escrita em `x0`. Os registradores só voltam para a memória se o programa mandar, com um store. É por isso que a função `imprime_decimal` do programa de teste salva `ra` na pilha (`sw ra, 12(sp)`) no início e o restaura (`lw ra, 12(sp)`) antes de retornar, como faria qualquer função que precisa preservar o endereço de retorno.

---

## 8. O barramento

O barramento é o único caminho entre a CPU e a memória/periféricos. Tem três partes:

| Parte | Largura | No código | Função |
|---|---|---|---|
| Endereços | 32 bits | `self.endereco` | Diz **onde** ler ou gravar |
| Dados | 32 bits | `self.dados` | Carrega **o valor** |
| Controle | R / W | `self.controle` | Diz **se** é leitura (`R`) ou escrita (`W`) |

Em cada acesso, `Barramento.selecionar()` percorre os blocos e escolhe o que contém aquele endereço (é o "decodificador de endereços"). Depois confere a **permissão**:

- Endereço dentro de um bloco e permissão correta: o acesso acontece.
- Endereço dentro do bloco reservado (`0x90000 - 0x9FBFF`): `BusError`, pois ele não aceita leitura nem escrita.
- Endereço fora de qualquer bloco, ou acesso que atravessa a fronteira entre dois blocos: `BusError`.

A busca de instrução usa o mesmo barramento dos dados (`read32`), que é característico da arquitetura de von Neumann.

---

## 9. A saída: VRAM, terminal e fim do programa

O simulador tem quatro formas de mostrar o que aconteceu.

**1. VRAM (E/S programada).** O programa grava caracteres ASCII na VRAM com `sw` ou `sb`. A cada `n_video` instruções, `run()` chama `VRAM.exibir()`, que desenha no terminal as linhas da matriz como texto (cada linha da matriz de 32 colunas é uma linha de tela). Valores fora de `32..126` aparecem como espaço. O programa de teste escreve três linhas (a tela completa mostra 8):

```
+--------------------------------+
|SOMA=55                         |
|FAT=120                         |
|RV32I OK                        |
+--------------------------------+
```

**2. Terminal (E/S mapeada).** Um `sb` para o endereço `0x9FC00` faz o byte aparecer imediatamente na tela, sem passar pela matriz. É assim que o programa de teste imprime o `OK`.

**3. Fim do programa.** `ECALL` e `EBREAK` marcam `self.parada = True` e guardam em `codigo_saida` o valor de `a0`. O `run()` sai do laço. Por convenção o programa de teste termina com `a0 = 0` (sucesso) ou `a0 = 1` (falha, ao cair no rótulo `falha`).

**4. Estado final.** `cpu.dump()` imprime o PC, o total de instruções executadas e os 32 registradores com o nome ABI.

---

## 10. Instruções implementadas

Todas as instruções da Figura 2 do enunciado, mais load/store, que o projeto exige (a VRAM é gravada com `sw`).

| Categoria | Instruções |
|---|---|
| Shifts | `SLL` `SLLI` `SRL` `SRLI` `SRA` `SRAI` |
| Aritmética | `ADD` `ADDI` `SUB` `LUI` `AUIPC` |
| Lógica | `XOR` `XORI` `OR` `ORI` `AND` `ANDI` |
| Comparação | `SLT` `SLTI` `SLTU` `SLTIU` |
| Desvios | `BEQ` `BNE` `BLT` `BGE` `BLTU` `BGEU` |
| Salto e link | `JAL` `JALR` |
| Memória | `LB` `LH` `LW` `LBU` `LHU` `SB` `SH` `SW` |
| Sincronização | `FENCE` `FENCE.I` (não fazem nada neste simulador) |
| Ambiente | `ECALL` `EBREAK` (encerram a execução) |

Detalhes de comportamento:

- **Shifts:** só os 5 bits menores da quantidade contam (deslocar 32 ou mais não existe). `SRL` preenche com zeros e `SRA` preserva o sinal.
- **SLT / SLTI:** comparam **com sinal**. **SLTU / SLTIU:** comparam **sem sinal**. No `SLTIU` o imediato primeiro recebe extensão de sinal e depois é comparado sem sinal, então `sltiu t1, t0, -15` compara com `0xFFFFFFF1`.
- **LUI:** carrega o imediato nos 20 bits de cima (`rd = imm << 12`). **AUIPC:** soma esse valor ao PC da própria instrução. Juntos com `ADDI` formam constantes de 32 bits e endereços.
- **JAL:** guarda `PC + 4` em `rd` (endereço de retorno) e salta para `PC + imm`. **JALR:** salta para `rs1 + imm` com o bit 0 zerado; é o `ret` quando `rs1 = ra` e `rd = zero`.
- Overflow aritmético é ignorado (o resultado "dá a volta" em 32 bits), como no RV32I.

---

## 11. Como executar

Requer Python 3.10 ou mais novo (o código usa `match`). No Colab funciona sem instalar nada.

```bash
python atp_organizacao_de_computadores_6o_sem_2026_v2.py
```

O programa monta o computador, carrega o programa de teste a partir do endereço `0x0`, executa mostrando a VRAM a cada 250 instruções, e termina mostrando a VRAM final e os registradores.

Para usar em seu próprio código:

```python
bus = Barramento()
bus.carregar(0x0, [0x00500093, 0x00000073])   # addi x1, x0, 5 ; ecall
cpu = CPU(bus)
cpu.run(max_instrucoes=1000, n_video=100)
cpu.dump()
```

`PROGRAMA_TESTE` é uma lista de palavras de 32 bits em hexadecimal, com o assembly equivalente em comentário. Para rodar outro programa, gere os códigos de máquina em <https://godbolt.org/> (compilador RISC-V com `-march=rv32i`) e passe a lista para `bus.carregar`.

### O que o programa de teste executa

1. Shifts, lógicas e comparações, com conferência dos resultados.
2. `LUI`, `AUIPC`, `JAL` e `JALR`.
3. Loads e stores de byte, meia-palavra e palavra, com e sem sinal.
4. Os seis desvios, tomados e não tomados.
5. Laço (soma de 1 a 10 = 55) e chamada de função (fatorial de 5 = 120).
6. Escrita na VRAM com `sw`.
7. Escrita no terminal com `sb`.
8. `FENCE`, `FENCE.I` e `ECALL`.

Cada resultado é comparado com o valor esperado, e qualquer divergência desvia para `falha`.

---

## 12. Limitações

- Ciclo único: uma instrução por vez, sem pipeline.
- Sem memória cache.
- Sem interrupções e sem registradores de controle (CSR).
- Acessos desalinhados são aceitos (o hardware real pode exigir alinhamento).
- `FENCE` e `FENCE.I` não fazem nada, porque há uma só CPU e não há cache de instruções.
