#!/usr/bin/env bash
# Astra Personal AI Runtime - Local LLM Setup & Installation Script
# Configured for Linux (Arch / CachyOS / Ubuntu / Debian / Fedora)
# Hardware detected: AMD Ryzen 7 5700U with Radeon Graphics (14GB RAM)

set -e

CYAN='\033[0;36m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

echo -e "${CYAN}====================================================${NC}"
echo -e "${CYAN}       Astra AI — Local LLM Setup Wizard           ${NC}"
echo -e "${CYAN}====================================================${NC}"

# 1. System & Hardware Detection
echo -e "\n${GREEN}[1/4] Detecting System & Hardware...${NC}"
ARCH=$(uname -m)
OS=$(uname -s)
echo "  • Operating System: $OS ($ARCH)"

CPU_NAME=$(lscpu | grep "Model name" | sed 's/Model name:[ \t]*//' || echo "Unknown CPU")
TOTAL_RAM=$(free -h | awk '/^Mem:/ {print $2}')
echo "  • Processor: $CPU_NAME"
echo "  • Total System RAM: $TOTAL_RAM"

RECOMMENDED_MODEL="qwen2.5:3b"
FALLBACK_MODEL="llama3.2:3b"

echo -e "  • Recommended LLM for this hardware: ${CYAN}$RECOMMENDED_MODEL${NC} (or ${CYAN}$FALLBACK_MODEL${NC})"
echo "    Fast inference on AMD Ryzen 8-core CPU with low memory footprint (~2GB RAM)."

# 2. Check / Install Ollama
echo -e "\n${GREEN}[2/4] Checking Ollama Installation...${NC}"
if command -v ollama &> /dev/null; then
    OLLAMA_VERSION=$(ollama --version 2>&1 || echo "installed")
    echo -e "  • Ollama is already installed: ${GREEN}$OLLAMA_VERSION${NC}"
else
    echo -e "  • Ollama not found in PATH. Checking package manager..."
    if command -v pacman &> /dev/null; then
        echo -e "  • Detected Pacman (Arch / CachyOS)."
        echo -e "  • Recommended package: ${CYAN}ollama-vulkan${NC} (enables AMD Radeon GPU acceleration!)"
        echo -e "${YELLOW}  • To install via pacman, run:${NC}"
        echo -e "      sudo pacman -S ollama-vulkan"
        echo -e "${YELLOW}  • Or via official install script:${NC}"
        echo -e "      curl -fsSL https://ollama.com/install.sh | sh"
        
        read -p "Would you like to install Ollama now? (y/N): " -n 1 -r
        echo
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            if sudo pacman -S --needed --noconfirm ollama-vulkan 2>/dev/null; then
                echo -e "${GREEN}  ✓ Successfully installed ollama-vulkan!${NC}"
            elif sudo pacman -S --needed --noconfirm ollama 2>/dev/null; then
                echo -e "${GREEN}  ✓ Successfully installed ollama!${NC}"
            else
                echo -e "  • Trying official installer..."
                curl -fsSL https://ollama.com/install.sh | sh
            fi
        fi
    else
        echo -e "  • Installing via official installer script:"
        curl -fsSL https://ollama.com/install.sh | sh
    fi
fi

# 3. Ensure Ollama Service is Running
echo -e "\n${GREEN}[3/4] Verifying Ollama Service...${NC}"
if curl -s http://localhost:11434/api/version &> /dev/null; then
    echo -e "  • ${GREEN}Ollama service is currently running on http://localhost:11434${NC}"
else
    echo -e "  • Ollama service is not currently running. Starting service..."
    if command -v systemctl &> /dev/null && systemctl --user list-unit-files | grep -q "ollama.service"; then
        systemctl --user start ollama || true
    fi

    # Fallback to background process if service start didn't bind port
    if ! curl -s http://localhost:11434/api/version &> /dev/null; then
        if command -v ollama &> /dev/null; then
            echo -e "  • Starting 'ollama serve' in background..."
            nohup ollama serve > /tmp/ollama.log 2>&1 &
            sleep 2
        fi
    fi

    if curl -s http://localhost:11434/api/version &> /dev/null; then
        echo -e "  • ${GREEN}✓ Ollama server successfully started!${NC}"
    else
        echo -e "${YELLOW}  • Note: Start the Ollama server by running: ollama serve${NC}"
    fi
fi

# 4. Pull Model
echo -e "\n${GREEN}[4/4] Setting up Model ($RECOMMENDED_MODEL)...${NC}"
if curl -s http://localhost:11434/api/version &> /dev/null; then
    echo -e "  • Pulling model: ${CYAN}$RECOMMENDED_MODEL${NC} (this may take 1-2 minutes)..."
    ollama pull "$RECOMMENDED_MODEL" || {
        echo -e "${YELLOW}  • Trying fallback: $FALLBACK_MODEL${NC}"
        ollama pull "$FALLBACK_MODEL"
        RECOMMENDED_MODEL="$FALLBACK_MODEL"
    }

    echo -e "\n${GREEN}====================================================${NC}"
    echo -e "${GREEN}  ✓ Setup Complete! Local LLM is ready for Astra.   ${NC}"
    echo -e "${GREEN}====================================================${NC}"
    echo -e "Model: ${CYAN}$RECOMMENDED_MODEL${NC}"
    echo -e "Endpoint: ${CYAN}http://localhost:11434${NC}"
    echo -e "\nTo test the model with Astra, run:"
    echo -e "  ${CYAN}python3 -m astra.cli llm test \"Hello Astra\"${NC}"
    echo -e "To launch the Text Eye UI:"
    echo -e "  ${CYAN}python3 -m astra.cli ui${NC}\n"
else
    echo -e "\n${YELLOW}====================================================${NC}"
    echo -e "${YELLOW}  Ollama server is not yet reachable on port 11434. ${NC}"
    echo -e "${YELLOW}====================================================${NC}"
    echo -e "To start Ollama manually, run:"
    echo -e "  ${CYAN}ollama serve${NC}"
    echo -e "And pull the model:"
    echo -e "  ${CYAN}ollama pull $RECOMMENDED_MODEL${NC}\n"
fi
